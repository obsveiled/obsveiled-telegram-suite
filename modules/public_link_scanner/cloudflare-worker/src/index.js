const tgApi = (env) => `https://api.telegram.org/bot${env.BOT_TOKEN}`;

async function tg(env, method, body) {
  const response = await fetch(`${tgApi(env)}/${method}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
  const result = await response.json();
  if (!response.ok || !result.ok) {
    throw new Error(`Telegram API ${method} failed`);
  }
  return result.result;
}

function json(body, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      "content-type": "application/json",
      "cache-control": "no-store",
    },
  });
}

function validRequestId(value) {
  return /^[0-9a-f-]{36}$/i.test(value);
}

async function encryptInput(value, env) {
  const encodedKey = env.LOGIN_INPUT_KEY || "";
  const raw = Uint8Array.from(atob(encodedKey), (char) => char.charCodeAt(0));
  if (raw.length !== 32) {
    throw new Error("Invalid login encryption key");
  }

  const key = await crypto.subtle.importKey(
    "raw", raw, { name: "AES-GCM" }, false, ["encrypt"]
  );
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const encrypted = new Uint8Array(await crypto.subtle.encrypt(
    { name: "AES-GCM", iv },
    key,
    new TextEncoder().encode(value)
  ));
  const combined = new Uint8Array(iv.length + encrypted.length);
  combined.set(iv);
  combined.set(encrypted, iv.length);
  return btoa(String.fromCharCode(...combined));
}

async function loginStateCall(env, requestId, path, method = "GET", body = null) {
  const id = env.LOGIN_STATE.idFromName(requestId);
  const stub = env.LOGIN_STATE.get(id);
  const response = await stub.fetch(`https://login-state${path}`, {
    method,
    headers: { "content-type": "application/json" },
    body: body === null ? undefined : JSON.stringify(body),
  });

  const responseText = await response.text();
  let data = {};
  if (responseText.trim()) {
    try {
      data = JSON.parse(responseText);
    } catch {
      throw new Error(`LoginState ${path} returned invalid JSON`);
    }
  }
  if (!response.ok) {
    throw new Error(`LoginState ${path} failed: ${response.status}`);
  }
  return data;
}


async function userStateCall(env, userId, path, method = "GET", body = null) {
  const id = env.USER_STATE.idFromName(String(userId));
  const stub = env.USER_STATE.get(id);
  const response = await stub.fetch(`https://user-state${path}`, {
    method,
    headers: { "content-type": "application/json" },
    body: body === null ? undefined : JSON.stringify(body),
  });
  const responseText = await response.text();
  let data = {};
  if (responseText.trim()) {
    try { data = JSON.parse(responseText); }
    catch { throw new Error(`UserState ${path} returned invalid JSON`); }
  }
  if (!response.ok) throw new Error(`UserState ${path} failed: ${response.status}`);
  return data;
}

async function clearRequestState(env, requestId, knownChatId = null, knownOwnerId = null) {
  const chatId = knownChatId || await env.SCAN_STATE.get(`request:${requestId}`);
  const ownerId = knownOwnerId || await env.SCAN_STATE.get(`owner:${requestId}`);
  if (chatId && await env.SCAN_STATE.get(`active:${chatId}`) === requestId) {
    await env.SCAN_STATE.delete(`active:${chatId}`);
  }
  if (ownerId) {
    try { await userStateCall(env, ownerId, "/release", "POST", { request_id: requestId }); } catch (_) {
      // Best-effort lease release; UserState alarm expires abandoned reservations.
    }
  }
  await Promise.all([
    env.SCAN_STATE.delete(`owner:${requestId}`),
    env.SCAN_STATE.delete(`request:${requestId}`),
    env.SCAN_STATE.delete(`loginmode:${requestId}`),
    env.SCAN_STATE.delete(`phase:${requestId}`),
    env.SCAN_STATE.delete(`input:${requestId}`),
    env.SCAN_STATE.delete(`scan:${requestId}`),
    env.SCAN_STATE.delete(`heartbeat:${requestId}`),
    env.SCAN_STATE.delete(`created:${requestId}`),
    env.SCAN_STATE.delete(`cancel:${requestId}`),
  ]);
  try { await loginStateCall(env, requestId, "/clear", "POST"); } catch (_) {
    // KV cleanup must complete even if the Durable Object has expired.
  }
}

async function isRequestStale(env, requestId) {
  // A queued workflow has not claimed its one-time scan key yet. Do not expire
  // it merely because GitHub Actions is taking longer than expected to start.
  const stillQueued = await env.SCAN_STATE.get(`scan:${requestId}`);
  if (stillQueued) return false;

  const ownerId = await env.SCAN_STATE.get(`owner:${requestId}`);
  if (ownerId) {
    try {
      const leaseState = await userStateCall(env, ownerId, "/state");
      const active = leaseState.active;
      // The Durable Object lease is authoritative. It can remain healthy even
      // if a KV heartbeat write was temporarily unavailable.
      if (active?.request_id === requestId && active.expires_at > Date.now()) {
        return false;
      }
      return true;
    } catch (_) {
      // Fall back to heartbeat metadata if the per-user Durable Object is down.
    }
  }

  const heartbeat = await env.SCAN_STATE.get(`heartbeat:${requestId}`);
  if (heartbeat) {
    const lastSeen = Number(heartbeat);
    return !Number.isFinite(lastSeen) || Date.now() - lastSeen > 90_000;
  }
  const createdValue = await env.SCAN_STATE.get(`created:${requestId}`);
  if (createdValue === null) {
    // Legacy requests predate heartbeat metadata.
    try {
      const state = await loginStateCall(env, requestId, "/phase");
      return !state.phase;
    } catch (_) {
      return true;
    }
  }
  const created = Number(createdValue);
  // Once claimed, allow the runner time to publish its first heartbeat.
  return Number.isFinite(created) && created > 0 && Date.now() - created > 3 * 60_000;
}

async function deleteUserMessage(env, chatId, messageId) {
  try {
    await tg(env, "deleteMessage", {
      chat_id: chatId,
      message_id: messageId,
    });
  } catch (_) {
    // Best effort only; Telegram may reject deletion.
  }
}

async function processScannerUpdate(update, env) {
  const callback = update.callback_query;
  if (callback) {
    const data = String(callback.data || "");
    const callbackChat = callback.message?.chat;
    if (!data.startsWith("scan_mode:") || !callbackChat || callbackChat.type !== "private") {
      return;
    }
    await tg(env, "answerCallbackQuery", { callback_query_id: callback.id });
    const selectedMode = data.slice("scan_mode:".length);
    if (!["qr", "otp"].includes(selectedMode)) return;
    await processUpdate({
      message: {
        chat: callbackChat,
        from: callback.from,
        text: selectedMode === "qr" ? "/scan qr" : "/scan otp",
        message_id: callback.message.message_id,
      },
    }, env);
    return;
  }

  const message = update.message;
  if (
    !message ||
    !message.chat ||
    message.chat.type !== "private" ||
    !message.from ||
    typeof message.text !== "string"
  ) {
    return;
  }

  const chatId = String(message.chat.id);
  const userId = String(message.from.id);
  const rawText = message.text;
  const command = rawText.trim();
  const commandParts = command.split(" ").filter(Boolean);
  const commandName = (commandParts[0] || "").split("@")[0];
  const requestedMode = (commandParts[1] || "menu").toLowerCase();

  if (command === "/id") {
    await tg(env, "sendMessage", {
      chat_id: chatId,
      text: `Telegram user ID kamu: ${userId}`,
    });
    return;
  }

  if (command === "/start" || command === "/help") {
    await tg(env, "sendMessage", {
      chat_id: chatId,
      text:
        "Telegram Public Link Scanner\n\n" +
        "/id - lihat ID Telegram\n" +
        "/scan - mulai dan pilih metode login\n" +
        "/scan qr - login dengan QR resmi Telegram\n" +
        "/scan otp - login dengan nomor telepon dan kode (SMS jika tersedia)\n" +
        "/cancel - hentikan semua proses milikmu\n" +
        "/clearall - hentikan dan bersihkan semua proses milikmu\n\n" +
        "🔒 Scan hanya memeriksa profil dan channel publik milikmu.\n" +
        "Bot terbuka untuk semua pengguna Telegram. Batas penggunaan: 5 scan per jam.",
    });
    return;
  }

  const activeKey = `active:${chatId}`;
  let activeRequest = await env.SCAN_STATE.get(activeKey);
  if (activeRequest && await isRequestStale(env, activeRequest)) {
    await clearRequestState(env, activeRequest, chatId);
    activeRequest = null;
  }

  if (commandName === "/cancel" || commandName === "/clearall") {
    // Reconcile the KV request pointer with the atomic per-user reservation.
    // This also lets /clearall recover a lease whose KV pointer was lost.
    let userState = { active: null };
    try {
      userState = await userStateCall(env, userId, "/state");
    } catch (_) {
      // The KV pointer is enough to cancel a known request even if the
      // per-user Durable Object is temporarily unavailable.
      if (!activeRequest) {
        await tg(env, "sendMessage", {
          chat_id: chatId,
          text: "Status proses belum dapat diperiksa. Coba /cancel atau /clearall lagi sebentar.",
        });
        return;
      }
    }
    const requestIds = new Set();
    if (activeRequest) requestIds.add(activeRequest);
    if (userState.active?.request_id) requestIds.add(userState.active.request_id);

    if (requestIds.size === 0) {
      await tg(env, "sendMessage", {
        chat_id: chatId,
        text: "Tidak ada proses scan/login milikmu yang aktif.",
      });
      return;
    }

    // Each cleanup checks request ownership before releasing the user's lease.
    for (const requestId of requestIds) {
      await clearRequestState(env, requestId, chatId, userId);
    }
    await tg(env, "sendMessage", {
      chat_id: chatId,
      text:
        "Permintaan diterima. Semua proses scan/login milikmu dihentikan dan status sementara dibersihkan. " +
        "Jika runner sedang menjalankan operasi Telegram, penghentiannya dapat memerlukan beberapa detik.",
    });
    return;
  }

  if (activeRequest) {
    const loginState = await loginStateCall(env, activeRequest, "/phase");
    let phase = loginState.phase;

    // Request a replacement OTP inside the existing Telethon authorization
    // session. This must not dispatch a second workflow or a second login.
    if (commandName === "/resend") {
      const pendingState = await loginStateCall(env, activeRequest, "/pending");
      if (phase !== "otp" || pendingState.pending) {
        await deleteUserMessage(env, chatId, message.message_id);
        await tg(env, "sendMessage", {
          chat_id: chatId,
          text: pendingState.pending
            ? "Input sebelumnya masih diproses. Tunggu sebentar."
            : "Perintah /resend hanya tersedia saat bot sedang menunggu kode OTP.",
        });
        return;
      }
      const encrypted = await encryptInput(
        JSON.stringify({ phase: "otp", value: "__RESEND__" }),
        env
      );
      const submitted = await loginStateCall(
        env, activeRequest, "/submit", "POST",
        { phase: "otp", value: encrypted }
      );
      await deleteUserMessage(env, chatId, message.message_id);
      await tg(env, "sendMessage", {
        chat_id: chatId,
        text: submitted.accepted
          ? "Permintaan kode ulang sedang diproses. Tunggu kode terbaru dari Telegram."
          : "Permintaan kode ulang belum diterima. Tunggu instruksi bot lalu coba lagi.",
      });
      return;
    }

    if (command.startsWith("/")) {
      await tg(env, "sendMessage", {
        chat_id: chatId,
        text: "Proses masih aktif. Gunakan /resend untuk meminta kode OTP baru, atau /cancel untuk menghentikan proses.",
      });
      return;
    }
    if (!phase) {
      // The runner may still be connecting to Telegram after the Worker has
      // reserved the request. Accept only an unambiguous phone number here;
      // LoginState keeps it encrypted until the runner activates the phone phase.
      const earlyPhone = rawText.replace(/[\\s()-]/g, "");
      if (!/^\\+[1-9]\\d{7,14}$/.test(earlyPhone)) {
        await deleteUserMessage(env, chatId, message.message_id);
        await tg(env, "sendMessage", {
          chat_id: chatId,
          text: "Sesi login masih disiapkan. Tunggu permintaan nomor telepon, lalu kirim nomor dengan format internasional.",
        });
        return;
      }
      phase = "phone";
    }

    const pendingState = await loginStateCall(env, activeRequest, "/pending");
    if (pendingState.pending) {
      await deleteUserMessage(env, chatId, message.message_id);
      await tg(env, "sendMessage", {
        chat_id: chatId,
        text: "Input sebelumnya masih diproses. Tunggu sebentar dan jangan kirim berulang.",
      });
      return;
    }

    const trimmed = rawText.trim();
    let normalized = rawText;

    // KV may briefly expose the previous login phase.
    // Recognize a numeric OTP if the stale phase still says "phone".
    const phoneCandidate = rawText.replace(/[\s()-]/g, "");
    const otpCandidate = rawText.replace(/\s+/g, "");

    if (
      phase === "phone" &&
      !/^\+[1-9]\d{7,14}$/.test(phoneCandidate) &&
      /^\d{4,8}$/.test(otpCandidate)
    ) {
      phase = "otp";
    }

    if (phase === "phone") {
      normalized = rawText.replace(/[\s()-]/g, "");
      if (!/^\+[1-9]\d{7,14}$/.test(normalized)) {
        await deleteUserMessage(env, chatId, message.message_id);
        await tg(env, "sendMessage", {
          chat_id: chatId,
          text: "Format nomor tidak valid. Contoh: +628123456789. Coba kirim lagi.",
        });
        return;
      }
    } else if (phase === "otp") {
      normalized = rawText.replace(/\s+/g, "");
      if (!/^\d{4,8}$/.test(normalized)) {
        await deleteUserMessage(env, chatId, message.message_id);
        await tg(env, "sendMessage", {
          chat_id: chatId,
          text: "Format OTP tidak valid. Kirim angka OTP yang benar.",
        });
        return;
      }
    } else if (phase === "2fa") {
      if (!trimmed || rawText.length > 512) {
        await deleteUserMessage(env, chatId, message.message_id);
        await tg(env, "sendMessage", {
          chat_id: chatId,
          text: "Password 2FA kosong atau terlalu panjang. Coba kirim lagi.",
        });
        return;
      }
    } else {
      await deleteUserMessage(env, chatId, message.message_id);
      await tg(env, "sendMessage", {
        chat_id: chatId,
        text: "Tahap login tidak dikenali. Batalkan dengan /cancel lalu mulai ulang.",
      });
      return;
    }

    const encrypted = await encryptInput(
      JSON.stringify({ phase, value: normalized }),
      env
    );
    const submitted = await loginStateCall(
      env,
      activeRequest,
      "/submit",
      "POST",
      { phase, value: encrypted }
    );
    if (!submitted.accepted) {
      await deleteUserMessage(env, chatId, message.message_id);
      await tg(env, "sendMessage", {
        chat_id: chatId,
        text: "Input sebelumnya masih diproses atau tahap login sudah berubah. Tunggu instruksi berikutnya.",
      });
      return;
    }

    await deleteUserMessage(env, chatId, message.message_id);
    await tg(env, "sendMessage", {
      chat_id: chatId,
      text: "Input diterima. Tunggu instruksi berikutnya.",
    });
    return;
  }

  if (commandName !== "/scan") return;
  if (!["menu", "qr", "otp"].includes(requestedMode)) {
    await tg(env, "sendMessage", {
      chat_id: chatId,
      text: "Metode tidak dikenal. Gunakan /scan, /scan qr, atau /scan otp.",
    });
    return;
  }

  if (requestedMode === "menu") {
    await tg(env, "sendMessage", {
      chat_id: chatId,
      text:
        "🔎 *Telegram Public Link Scanner*\n\n" +
        "Pilih metode login untuk memulai pemindaian akun Telegram milikmu.\n\n" +
        "🔳 *QR Code* — pindai menggunakan perangkat lain yang sudah login.\n" +
        "📱 *OTP* — gunakan nomor telepon dan kode verifikasi. SMS bergantung pada metode yang disediakan Telegram.",
      parse_mode: "Markdown",
      reply_markup: {
        inline_keyboard: [
          [{ text: "🔳 Login via QR", callback_data: "scan_mode:qr" }],
          [{ text: "📱 Login via OTP", callback_data: "scan_mode:otp" }],
        ],
      },
    });
    return;
  }

  // Atomically reserve one active scan and consume the hourly quota per user.
  const requestId = crypto.randomUUID();
  const reservation = await userStateCall(env, userId, "/reserve", "POST", {
    request_id: requestId,
    max_scans: 5,
  });
  if (!reservation.accepted) {
    const text = reservation.reason === "rate_limit"
      ? "Batas penggunaan tercapai (5 scan per jam). Silakan coba lagi nanti."
      : "Masih ada proses scan yang aktif. Tunggu sampai selesai sebelum memulai scan baru.";
    await tg(env, "sendMessage", { chat_id: chatId, text });
    return;
  }

  await env.SCAN_STATE.put(`scan:${requestId}`, chatId, { expirationTtl: 3600 });
  await env.SCAN_STATE.put(`created:${requestId}`, String(Date.now()), { expirationTtl: 3600 });
  await env.SCAN_STATE.put(`request:${requestId}`, chatId, { expirationTtl: 3600 });
  await env.SCAN_STATE.put(`owner:${requestId}`, userId, { expirationTtl: 3600 });
  await env.SCAN_STATE.put(`loginmode:${requestId}`, requestedMode, { expirationTtl: 3600 });
  await env.SCAN_STATE.put(activeKey, requestId, { expirationTtl: 3600 });

  const [owner, repo] = (env.GITHUB_REPO || "").split("/");
  if (!owner || !repo) {
    await clearRequestState(env, requestId, chatId);
    throw new Error("GITHUB_REPO must be owner/repo");
  }

  const response = await fetch(
    `https://api.github.com/repos/${owner}/${repo}/actions/workflows/scan.yml/dispatches`,
    {
      method: "POST",
      headers: {
        "accept": "application/vnd.github+json",
        "authorization": `Bearer ${env.GITHUB_PAT}`,
        "x-github-api-version": "2022-11-28",
        "content-type": "application/json",
        "user-agent": "telegram-public-link-scanner",
      },
      body: JSON.stringify({
        ref: "main",
        inputs: { request_id: requestId, login_mode: requestedMode },
      }),
    }
  );

  if (response.status !== 204) {
    await clearRequestState(env, requestId, chatId);
    await tg(env, "sendMessage", {
      chat_id: chatId,
      text:
        "Workflow tidak dapat dimulai. Periksa GitHub PAT, repository, " +
        "dan file workflow.",
    });
    return;
  }

  await tg(env, "sendMessage", {
    chat_id: chatId,
    text: requestedMode === "otp"
      ? "📱 *Mode OTP dipilih!*\n\nMenyiapkan sesi aman... Setelah siap, masukkan nomor Telegram dengan kode negara (contoh: +628...).\n\n⚠️ Kode verifikasi dan password 2FA hanya masukkan di chat privat bot ini."
      : "🔳 *Mode QR dipilih!*\n\nMenyiapkan QR login resmi Telegram. Buka Telegram → Settings → Devices → Link Desktop Device saat QR muncul.\n\n🔐 Jangan bagikan QR kepada siapa pun.",
    parse_mode: "Markdown",
  });
}


async function forwardToBoardMonitor(update, env) {
  if (!env.BOARD_MONITOR_QUEUE) {
    throw new Error("Board Monitor queue is not configured");
  }
  const response = await env.BOARD_MONITOR_QUEUE
    .get(env.BOARD_MONITOR_QUEUE.idFromName("board-monitor"))
    .fetch("https://board-monitor-queue/enqueue", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ update }),
    });
  if (!response.ok) {
    throw new Error(`Board Monitor queue returned ${response.status}`);
  }
  const result = await response.json();
  if (!result.queued && !result.duplicate) {
    throw new Error("Board Monitor update was not queued");
  }
}

async function processUpdate(update, env) {
  const callback = update.callback_query;
  if (callback && String(callback.data || "").startsWith("scan_mode:")) {
    return processScannerUpdate(update, env);
  }
  if (callback) {
    return forwardToBoardMonitor(update, env);
  }

  const message = update.message;
  const chat = message?.chat || callback?.message?.chat;
  const user = message?.from || callback?.from;
  if (chat?.type === "private" && user?.id !== undefined) {
    const chatId = String(chat.id);
    const activeRequest = await env.SCAN_STATE.get(`active:${chatId}`);
    const text = typeof message?.text === "string" ? message.text.trim() : "";
    const commandName = (text.split(/\s+/, 1)[0] || "").split("@")[0];
    const scannerCommands = new Set(["/scan", "/clearall", "/cancel", "/resend", "/id"]);
    let scannerAcceptsText = false;
    if (activeRequest) {
      try {
        const loginState = await loginStateCall(env, activeRequest, "/phase");
        scannerAcceptsText = !loginState.phase ||
          ["phone", "otp", "2fa"].includes(loginState.phase);
      } catch (_) {
        // Keep the login input path available if the phase lookup is transiently unavailable.
        scannerAcceptsText = true;
      }
    }
    const isLoginInput = activeRequest && (
      commandName === "/cancel" ||
      (!commandName.startsWith("/") && scannerAcceptsText)
    );
    if (isLoginInput || scannerCommands.has(commandName)) {
      return processScannerUpdate(update, env);
    }
  }

  return forwardToBoardMonitor(update, env);
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (url.pathname === "/health" && request.method === "GET") {
      return json({ ok: true });
    }

    if (url.pathname === "/telegram/webhook" && request.method === "POST") {
      if (
        request.headers.get("x-telegram-bot-api-secret-token") !==
        env.TELEGRAM_WEBHOOK_SECRET
      ) {
        return new Response("Forbidden", { status: 403 });
      }
      try {
        await processUpdate(await request.json(), env);
        return json({ ok: true });
      } catch (_) {
        return json({ ok: false, error: "update_failed" }, 500);
      }
    }

    if (
      request.method === "POST" &&
      ["/internal/queue/claim", "/internal/queue/ack", "/internal/queue/dead", "/internal/queue/stats"].includes(url.pathname)
    ) {
      const supplied = request.headers.get("x-suite-queue-secret") || "";
      const expected = String(env.BOARD_MONITOR_QUEUE_SECRET || "");
      if (!expected || supplied !== expected) return new Response("Forbidden", { status: 403 });
      const body = await request.json();
      const queue = env.BOARD_MONITOR_QUEUE.get(
        env.BOARD_MONITOR_QUEUE.idFromName("board-monitor")
      );
      const path = url.pathname.replace("/internal/queue", "");
      const response = await queue.fetch(`https://board-monitor-queue${path}`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(body),
      });
      return new Response(await response.text(), {
        status: response.status,
        headers: { "content-type": "application/json", "cache-control": "no-store" },
      });
    }

    if (request.method === "POST" && url.pathname === "/internal/claim") {
      if (request.headers.get("x-internal-secret") !== env.INTERNAL_SECRET) {
        return new Response("Forbidden", { status: 403 });
      }
      const body = await request.json();
      const requestId = String(body.request_id || "");
      if (!validRequestId(requestId)) {
        return json({ error: "invalid_request_id" }, 400);
      }

      const chatId = await env.SCAN_STATE.get(`scan:${requestId}`);
      if (!chatId) {
        return json({ error: "request_not_found_or_expired" }, 404);
      }
      await env.SCAN_STATE.delete(`scan:${requestId}`);
      const loginMode = (await env.SCAN_STATE.get(`loginmode:${requestId}`)) || "qr";
      return json({ chat_id: chatId, login_mode: loginMode });
    }

    if (request.method === "POST" && url.pathname === "/internal/heartbeat") {
      if (request.headers.get("x-internal-secret") !== env.INTERNAL_SECRET) return new Response("Forbidden", { status: 403 });
      const body = await request.json();
      const requestId = String(body.request_id || "");
      if (!validRequestId(requestId)) return json({ error: "invalid_request_id" }, 400);
      const chatId = await env.SCAN_STATE.get(`request:${requestId}`);
      if (!chatId || await env.SCAN_STATE.get(`active:${chatId}`) !== requestId) return json({ error: "request_not_active" }, 404);
      const ownerId = await env.SCAN_STATE.get(`owner:${requestId}`);
      if (!ownerId) return json({ error: "request_owner_missing" }, 404);
      const lease = await userStateCall(env, ownerId, "/touch", "POST", { request_id: requestId });
      if (!lease.ok) return json({ error: "user_lease_lost" }, 409);

      // Keep the KV routing pointers alive for the full scan, not just the
      // original one-hour TTL established at dispatch time.
      await Promise.all([
        env.SCAN_STATE.put(`heartbeat:${requestId}`, String(Date.now()), { expirationTtl: 120 }),
        env.SCAN_STATE.put(`active:${chatId}`, requestId, { expirationTtl: 3600 }),
        env.SCAN_STATE.put(`request:${requestId}`, chatId, { expirationTtl: 3600 }),
        env.SCAN_STATE.put(`owner:${requestId}`, ownerId, { expirationTtl: 3600 }),
      ]);
      return json({ ok: true });
    }

    if (request.method === "POST" && url.pathname === "/internal/phase") {
      if (request.headers.get("x-internal-secret") !== env.INTERNAL_SECRET) {
        return new Response("Forbidden", { status: 403 });
      }
      const body = await request.json();
      const requestId = String(body.request_id || "");
      const phase = String(body.phase || "");
      if (!validRequestId(requestId) || !["phone", "otp", "2fa", "busy"].includes(phase)) {
        return json({ error: "invalid_phase_request" }, 400);
      }

      const chatId = await env.SCAN_STATE.get(`request:${requestId}`);
      if (!chatId || await env.SCAN_STATE.get(`active:${chatId}`) !== requestId) {
        return json({ error: "request_not_active" }, 404);
      }

      await loginStateCall(env, requestId, "/phase", "POST", { phase });
      return json({ ok: true });
    }

    if (request.method === "POST" && url.pathname === "/internal/input") {
      if (request.headers.get("x-internal-secret") !== env.INTERNAL_SECRET) {
        return new Response("Forbidden", { status: 403 });
      }
      const body = await request.json();
      const requestId = String(body.request_id || "");
      if (!validRequestId(requestId)) {
        return json({ error: "invalid_request_id" }, 400);
      }

      const requestChatId = await env.SCAN_STATE.get(`request:${requestId}`);
      if (!requestChatId || await env.SCAN_STATE.get(`active:${requestChatId}`) !== requestId) {
        return json({ error: "request_not_active" }, 404);
      }

      const result = await loginStateCall(env, requestId, "/take", "POST");
      return json({ value: result.value || null });
    }

    if (request.method === "POST" && url.pathname === "/internal/finish") {
      if (request.headers.get("x-internal-secret") !== env.INTERNAL_SECRET) {
        return new Response("Forbidden", { status: 403 });
      }
      const body = await request.json();
      const requestId = String(body.request_id || "");
      if (!validRequestId(requestId)) {
        return json({ error: "invalid_request_id" }, 400);
      }

      await clearRequestState(env, requestId);
      return json({ ok: true });
    }

    return new Response("Not Found", { status: 404 });
  },
};


export class LoginState {
  constructor(ctx, env) {
    this.ctx = ctx;
    this.env = env;
  }

  async fetch(request) {
    const url = new URL(request.url);
    const rawBody = await request.text();
    const body = rawBody.trim() ? JSON.parse(rawBody) : {};

    if (request.method === "GET" && url.pathname === "/phase") {
      return json({ phase: (await this.ctx.storage.get("phase")) || null });
    }

    if (request.method === "GET" && url.pathname === "/pending") {
      return json({ pending: Boolean(await this.ctx.storage.get("input")) });
    }

    if (request.method === "POST" && url.pathname === "/phase") {
      const phase = String(body.phase || "");
      if (!["phone", "otp", "2fa", "busy"].includes(phase)) {
        return json({ error: "invalid_phase" }, 400);
      }

      await this.ctx.storage.transaction(async (txn) => {
        const pending = await txn.get("input");
        await txn.put("phase", phase);
        // Preserve a phone number submitted during the runner startup race.
        // Inputs for any other phase are stale and must be discarded.
        if (!pending || pending.phase !== phase) await txn.delete("input");
      });
      await this.ctx.storage.setAlarm(Date.now() + 30 * 60 * 1000);
      return json({ ok: true });
    }

    if (request.method === "POST" && url.pathname === "/submit") {
      const phase = String(body.phase || "");
      const value = body.value;
      if (!["phone", "otp", "2fa"].includes(phase) ||
          typeof value !== "string" || !value || value.length > 8192) {
        return json({ error: "invalid_input" }, 400);
      }

      const result = await this.ctx.storage.transaction(async (txn) => {
        const currentPhase = await txn.get("phase");
        const pending = await txn.get("input");
        // A phone number may arrive after reservation but just before the
        // runner activates its first login phase. Queue only that first input.
        const startupPhone = !currentPhase && phase === "phone";
        if (!currentPhase && !startupPhone) return { accepted: false, error: "no_phase" };
        if (pending) return { accepted: false, error: "busy" };
        if (currentPhase && currentPhase !== phase) {
          return { accepted: false, error: "phase_mismatch" };
        }
        await txn.put("input", { phase, value });
        return { accepted: true };
      });
      return json(result);
    }

    if (request.method === "POST" && url.pathname === "/take") {
      const result = await this.ctx.storage.transaction(async (txn) => {
        const input = await txn.get("input");
        if (!input) return { value: null };
        await txn.delete("input");
        await txn.delete("phase");
        return { value: input.value };
      });
      if (result.value) {
        await this.ctx.storage.deleteAlarm();
      }
      return json(result);
    }

    if (request.method === "POST" && url.pathname === "/clear") {
      await this.ctx.storage.transaction(async (txn) => {
        await txn.delete("phase");
        await txn.delete("input");
      });
      await this.ctx.storage.deleteAlarm();
      return json({ ok: true });
    }

    return new Response("Not Found", { status: 404 });
  }

  async alarm() {
    await this.ctx.storage.transaction(async (txn) => {
      await txn.delete("phase");
      await txn.delete("input");
    });
  }
}

// Per-user atomic quota and active-request lease. Each Telegram user maps to
// one Durable Object, so concurrent webhook deliveries serialize here.
export class UserState {
  constructor(ctx, env) { this.ctx = ctx; this.env = env; }

  async fetch(request) {
    const url = new URL(request.url);
    const raw = await request.text();
    const body = raw.trim() ? JSON.parse(raw) : {};

    if (request.method === "POST" && url.pathname === "/reserve") {
      const requestId = String(body.request_id || "");
      const maxScans = Math.max(1, Math.min(20, Number(body.max_scans) || 5));
      if (!/^[0-9a-f-]{36}$/i.test(requestId)) {
        return json({ error: "invalid_reservation" }, 400);
      }
      const now = Date.now();
      const result = await this.ctx.storage.transaction(async (txn) => {
        const active = await txn.get("active");
        if (active && active.expires_at > now) return { accepted: false, reason: "active" };
        if (active) await txn.delete("active");
        // Rolling one-hour quota: fixed clock windows allowed bursts at the
        // boundary (five scans just before and five just after each hour).
        const storedQuota = await txn.get("quota");
        const recentScans = (Array.isArray(storedQuota) ? storedQuota : [])
          .filter((timestamp) => Number.isFinite(timestamp) && timestamp <= now &&
            now - timestamp < 60 * 60_000);
        if (recentScans.length >= maxScans) {
          await txn.put("quota", recentScans);
          return { accepted: false, reason: "rate_limit" };
        }
        recentScans.push(now);
        await txn.put("quota", recentScans);
        await txn.put("active", { request_id: requestId, expires_at: now + 60 * 60_000 });
        return { accepted: true, count: recentScans.length };
      });
      if (result.accepted) await this.ctx.storage.setAlarm(now + 60 * 60_000);
      return json(result);
    }

    if (request.method === "POST" && url.pathname === "/touch") {
      const requestId = String(body.request_id || "");
      const now = Date.now();
      const result = await this.ctx.storage.transaction(async (txn) => {
        const active = await txn.get("active");
        if (!active || active.request_id !== requestId) return false;
        active.expires_at = now + 2 * 60_000;
        await txn.put("active", active);
        return true;
      });
      if (result) await this.ctx.storage.setAlarm(now + 2 * 60_000);
      return json({ ok: result });
    }

    if (request.method === "POST" && url.pathname === "/release") {
      const requestId = String(body.request_id || "");
      const released = await this.ctx.storage.transaction(async (txn) => {
        const active = await txn.get("active");
        if (!active || active.request_id !== requestId) return false;
        await txn.delete("active");
        return true;
      });
      if (released) await this.ctx.storage.deleteAlarm();
      return json({ released });
    }

    if (request.method === "GET" && url.pathname === "/state") {
      return json({ active: await this.ctx.storage.get("active") || null,
        quota: await this.ctx.storage.get("quota") || null });
    }
    return new Response("Not Found", { status: 404 });
  }

  async alarm() {
    const now = Date.now();
    const nextExpiry = await this.ctx.storage.transaction(async (txn) => {
      const active = await txn.get("active");
      if (!active || active.expires_at <= now) {
        await txn.delete("active");
        return null;
      }
      return active.expires_at;
    });
    if (nextExpiry) await this.ctx.storage.setAlarm(nextExpiry);
  }
}



export class BoardMonitorQueue {
  constructor(ctx, env) {
    this.ctx = ctx;
    this.env = env;
  }

  async fetch(request) {
    const url = new URL(request.url);
    if (request.method !== "POST") return new Response("Method Not Allowed", { status: 405 });
    let body;
    try {
      body = await request.json();
    } catch {
      return json({ error: "invalid_json" }, 400);
    }

    if (url.pathname === "/enqueue") {
      const update = body.update;
      const updateId = update?.update_id;
      if (!Number.isSafeInteger(updateId) || !update || typeof update !== "object") {
        return json({ error: "invalid_telegram_update" }, 400);
      }
      const result = await this.ctx.storage.transaction(async (txn) => {
        const recent = (await txn.get("recent_update_ids")) || [];
        if (recent.includes(updateId)) return { queued: false, duplicate: true };
        const pending = await txn.list({ prefix: "item:", limit: 5000 });
        if (pending.size >= 5000) return { queued: false, duplicate: false, full: true };
        const sequence = Number(await txn.get("next_sequence")) || 1;
        const key = `item:${String(sequence).padStart(16, "0")}`;
        await txn.put(key, {
          update_id: updateId,
          update,
          attempts: 0,
          lease_until: 0,
          lease_token: null,
        });
        const nextRecent = [...recent, updateId].slice(-10000);
        await txn.put("recent_update_ids", nextRecent);
        await txn.put("next_sequence", sequence + 1);
        return { queued: true, duplicate: false, key };
      });
      if (result.full) return json({ error: "queue_full" }, 503);
      return json(result, result.queued || result.duplicate ? 200 : 409);
    }

    if (url.pathname === "/claim") {
      const leaseSeconds = Math.max(30, Math.min(600, Number(body.lease_seconds) || 300));
      const now = Date.now();
      const result = await this.ctx.storage.transaction(async (txn) => {
        const items = await txn.list({ prefix: "item:", limit: 1 });
        const first = items.entries().next();
        if (first.done) return { item: null };
        const [key, item] = first.value;
        if (item.lease_until > now) return { item: null };
        if (item.attempts >= 20) {
          await txn.put(`dead:${key}`, {
            update_id: item.update_id,
            attempts: item.attempts,
            moved_at: now,
          });
          const deadItems = await txn.list({ prefix: "dead:", limit: 1001 });
          if (deadItems.size >= 1000) {
            const oldest = deadItems.keys().next().value;
            if (oldest) await txn.delete(oldest);
          }
          await txn.delete(key);
          return { item: null, discarded: true };
        }
        const leaseToken = crypto.randomUUID();
        const claimed = {
          ...item,
          attempts: item.attempts + 1,
          lease_until: now + leaseSeconds * 1000,
          lease_token: leaseToken,
        };
        await txn.put(key, claimed);
        return {
          item: {
            key,
            update_id: claimed.update_id,
            update: claimed.update,
            lease_token: leaseToken,
            attempts: claimed.attempts,
          },
        };
      });
      return json(result);
    }

    if (url.pathname === "/dead") {
      const deadItems = await this.ctx.storage.list({ prefix: "dead:", limit: 100 });
      return json({
        items: [...deadItems.entries()].map(([key, value]) => ({ key, ...value })),
      });
    }

    if (url.pathname === "/stats") {
      const pending = await this.ctx.storage.list({ prefix: "item:", limit: 5000 });
      const dead = await this.ctx.storage.list({ prefix: "dead:", limit: 1000 });
      return json({ pending: pending.size, dead_lettered: dead.size });
    }

    if (url.pathname === "/ack") {
      const key = String(body.key || "");
      const leaseToken = String(body.lease_token || "");
      if (!/^item:\d{16}$/.test(key) || !leaseToken) {
        return json({ error: "invalid_ack" }, 400);
      }
      const acked = await this.ctx.storage.transaction(async (txn) => {
        const item = await txn.get(key);
        if (!item || item.lease_token !== leaseToken || item.lease_until <= Date.now()) {
          return false;
        }
        await txn.delete(key);
        return true;
      });
      return json({ acked }, acked ? 200 : 409);
    }

    return new Response("Not Found", { status: 404 });
  }
}
