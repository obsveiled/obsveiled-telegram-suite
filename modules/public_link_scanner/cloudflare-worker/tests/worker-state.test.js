import test from "node:test";
import assert from "node:assert/strict";

import worker, { BoardMonitorQueue, LoginState, UserState } from "../src/index.js";

class MockStorage {
  constructor() {
    this.values = new Map();
    this.alarm = null;
  }

  async get(key) { return this.values.get(key); }
  async put(key, value) { this.values.set(key, value); }
  async delete(key) { return this.values.delete(key); }
  async list({ prefix = "", limit = 1000 } = {}) {
    return new Map([...this.values.entries()]
      .filter(([key]) => key.startsWith(prefix))
      .sort(([a], [b]) => a.localeCompare(b))
      .slice(0, limit));
  }
  async setAlarm(value) { this.alarm = value; }
  async deleteAlarm() { this.alarm = null; }

  async transaction(callback) {
    const txn = {
      get: async (key) => this.values.get(key),
      put: async (key, value) => { this.values.set(key, value); },
      delete: async (key) => { this.values.delete(key); },
      list: async ({ prefix = "", limit = 1000 } = {}) => new Map(
        [...this.values.entries()]
          .filter(([key]) => key.startsWith(prefix))
          .sort(([a], [b]) => a.localeCompare(b))
          .slice(0, limit)
      ),
    };
    return callback(txn);
  }
}


function makeBoardQueue() {
  const updates = [];
  const storage = new MockStorage();
  const queue = new BoardMonitorQueue({ storage }, {});
  return {
    updates,
    binding: {
      idFromName: () => "board-monitor",
      get: () => ({
        fetch: async (url, options = {}) => {
          const response = await queue.fetch(new Request(url, options));
          if (new URL(url).pathname === "/enqueue" && response.ok) {
            const body = JSON.parse(options.body);
            updates.push(body.update);
          }
          return response;
        },
      }),
    },
    queue,
    storage,
  };
}

function makeContext() {
  const storage = new MockStorage();
  return { storage, ctx: { storage } };
}

test("scanner internal endpoints reject missing or incorrect internal secrets", async () => {
  const env = {
    INTERNAL_SECRET: "scanner-internal-secret",
    SCAN_STATE: { get: async () => null, put: async () => {}, delete: async () => {} },
  };
  for (const secret of [null, "wrong-secret"]) {
    const headers = { "content-type": "application/json" };
    if (secret !== null) headers["x-internal-secret"] = secret;
    const response = await worker.fetch(
      new Request("https://worker.test/internal/phase", {
        method: "POST",
        headers,
        body: JSON.stringify({ request_id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", phase: "phone" }),
      }),
      env,
    );
    assert.equal(response.status, 403);
  }
});

test("webhook rejects requests without the configured Telegram secret", async () => {
  const response = await worker.fetch(
    new Request("https://worker.test/telegram/webhook", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ update_id: 1 }),
    }),
    { TELEGRAM_WEBHOOK_SECRET: "expected-secret" },
  );
  assert.equal(response.status, 403);
});

test("LoginState accepts one input only for the active phase and consumes it once", async () => {
  const { ctx, storage } = makeContext();
  const state = new LoginState(ctx, {});
  const phaseResponse = await state.fetch(new Request("https://login.test/phase", {
    method: "POST",
    body: JSON.stringify({ phase: "otp" }),
  }));
  assert.equal(phaseResponse.status, 200);

  const mismatch = await state.fetch(new Request("https://login.test/submit", {
    method: "POST",
    body: JSON.stringify({ phase: "phone", value: "encrypted-phone" }),
  }));
  assert.deepEqual(await mismatch.json(), { accepted: false, error: "phase_mismatch" });

  const submitted = await state.fetch(new Request("https://login.test/submit", {
    method: "POST",
    body: JSON.stringify({ phase: "otp", value: "encrypted-otp" }),
  }));
  assert.deepEqual(await submitted.json(), { accepted: true });

  const duplicate = await state.fetch(new Request("https://login.test/submit", {
    method: "POST",
    body: JSON.stringify({ phase: "otp", value: "second-value" }),
  }));
  assert.deepEqual(await duplicate.json(), { accepted: false, error: "busy" });

  const taken = await state.fetch(new Request("https://login.test/take", {
    method: "POST",
  }));
  assert.deepEqual(await taken.json(), { value: "encrypted-otp" });
  assert.equal(await storage.get("input"), undefined);
  assert.equal(await storage.get("phase"), undefined);

  const takenAgain = await state.fetch(new Request("https://login.test/take", {
    method: "POST",
  }));
  assert.deepEqual(await takenAgain.json(), { value: null });
});

test("LoginState permits only an early phone input before runner phase activation", async () => {
  const { ctx } = makeContext();
  const state = new LoginState(ctx, {});
  const earlyPhone = await state.fetch(new Request("https://login.test/submit", {
    method: "POST",
    body: JSON.stringify({ phase: "phone", value: "encrypted-phone" }),
  }));
  assert.deepEqual(await earlyPhone.json(), { accepted: true });

  const earlyOtp = await state.fetch(new Request("https://login.test/submit", {
    method: "POST",
    body: JSON.stringify({ phase: "otp", value: "encrypted-otp" }),
  }));
  assert.deepEqual(await earlyOtp.json(), { accepted: false, error: "no_phase" });
});

test("UserState enforces one active scan and releases only its matching request", async () => {
  const { ctx, storage } = makeContext();
  const state = new UserState(ctx, {});
  const reserve = (requestId) => state.fetch(new Request("https://user.test/reserve", {
    method: "POST",
    body: JSON.stringify({ request_id: requestId, rate_window: 123, max_scans: 5 }),
  }));

  assert.deepEqual(await (await reserve("11111111-1111-4111-8111-111111111111")).json(), {
    accepted: true, count: 1,
  });
  const initialLease = await storage.get("active");
  assert.ok(initialLease.expires_at - Date.now() > 59 * 60_000);
  assert.deepEqual(await (await reserve("22222222-2222-4222-8222-222222222222")).json(), {
    accepted: false, reason: "active",
  });

  const wrongRelease = await state.fetch(new Request("https://user.test/release", {
    method: "POST",
    body: JSON.stringify({ request_id: "22222222-2222-4222-8222-222222222222" }),
  }));
  assert.deepEqual(await wrongRelease.json(), { released: false });
  assert.equal((await storage.get("active")).request_id, "11111111-1111-4111-8111-111111111111");

  const rightRelease = await state.fetch(new Request("https://user.test/release", {
    method: "POST",
    body: JSON.stringify({ request_id: "11111111-1111-4111-8111-111111111111" }),
  }));
  assert.deepEqual(await rightRelease.json(), { released: true });
  assert.equal(await storage.get("active"), undefined);
});

test("UserState enforces the hourly scan quota even after active leases are released", async () => {
  const { ctx } = makeContext();
  const state = new UserState(ctx, {});
  for (let index = 1; index <= 5; index += 1) {
    const requestId = `00000000-0000-4000-8000-${String(index).padStart(12, "0")}`;
    const reserved = await state.fetch(new Request("https://user.test/reserve", {
      method: "POST",
      body: JSON.stringify({ request_id: requestId, rate_window: 456 + index, max_scans: 5 }),
    }));
    assert.equal((await reserved.json()).accepted, true);
    const released = await state.fetch(new Request("https://user.test/release", {
      method: "POST",
      body: JSON.stringify({ request_id: requestId }),
    }));
    assert.equal((await released.json()).released, true);
  }

  const sixth = await state.fetch(new Request("https://user.test/reserve", {
    method: "POST",
    body: JSON.stringify({
      request_id: "99999999-9999-4999-8999-999999999999",
      rate_window: 456,
      max_scans: 5,
    }),
  }));
  assert.deepEqual(await sixth.json(), { accepted: false, reason: "rate_limit" });
});


test("QR busy phase routes ordinary text to Board Monitor but keeps /cancel in scanner", async () => {
  const requestId = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
  const boardQueue = makeBoardQueue();
  const telegramCalls = [];
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (url, options = {}) => {
    const target = String(url);
    if (target.startsWith("https://board.test/")) {
      throw new Error("Board Monitor updates must use the Durable Object queue");
      return new Response(JSON.stringify({ ok: true }), { status: 200 });
    }
    if (target.includes("api.telegram.org")) {
      telegramCalls.push({ url: target, body: JSON.parse(options.body) });
      return new Response(JSON.stringify({ ok: true, result: true }), { status: 200 });
    }
    throw new Error(`Unexpected fetch target: ${target}`);
  };

  const env = {
    TELEGRAM_WEBHOOK_SECRET: "webhook-secret",
    BOARD_MONITOR_QUEUE: boardQueue.binding,
    BOT_TOKEN: "test-token",
    SCAN_STATE: {
      get: async (key) => key === "active:123" ? requestId : null,
      delete: async () => {},
    },
    LOGIN_STATE: {
      idFromName: (name) => name,
      get: () => ({
        fetch: async (url) => {
          const path = new URL(url).pathname;
          return new Response(JSON.stringify(
            path === "/phase" ? { phase: "busy" } : { ok: true }
          ), { status: 200 });
        },
      }),
    },
    USER_STATE: {
      idFromName: (name) => name,
      get: () => ({
        fetch: async (url) => {
          const path = new URL(url).pathname;
          return new Response(JSON.stringify(
            path === "/state" ? { active: null } : { released: true }
          ), { status: 200 });
        },
      }),
    },
  };

  const sendUpdate = async (text) => worker.fetch(
    new Request("https://worker.test/telegram/webhook", {
      method: "POST",
      headers: {
        "content-type": "application/json",
        "x-telegram-bot-api-secret-token": "webhook-secret",
      },
      body: JSON.stringify({
        update_id: text === "/cancel" ? 2 : 1,
        message: {
          message_id: 10,
          chat: { id: 123, type: "private" },
          from: { id: 123 },
          text,
        },
      }),
    }),
    env,
  );

  try {
    const ordinaryText = await sendUpdate("hello during QR login");
    assert.equal(ordinaryText.status, 200);
    assert.equal(boardQueue.updates.length, 1);
    assert.equal(boardQueue.updates[0].message.text, "hello during QR login");

    const cancel = await sendUpdate("/cancel");
    assert.equal(cancel.status, 200);
    assert.equal(boardQueue.updates.length, 1);
    assert.equal(telegramCalls.length, 1);
    assert.match(telegramCalls[0].url, /sendMessage$/);
  } finally {
    globalThis.fetch = originalFetch;
  }
});


test("queued GitHub scan is not marked stale while its one-time dispatch key exists", async () => {
  const requestId = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
  const boardQueue = makeBoardQueue();
  let clearedLoginState = false;
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (url, options = {}) => {
    const target = String(url);
    if (target.startsWith("https://board.test/")) {
      throw new Error("Board Monitor updates must use the Durable Object queue");
      return new Response(JSON.stringify({ ok: true }), { status: 200 });
    }
    throw new Error(`Unexpected fetch target: ${target}`);
  };

  const env = {
    TELEGRAM_WEBHOOK_SECRET: "webhook-secret",
    BOARD_MONITOR_QUEUE: boardQueue.binding,
    SCAN_STATE: {
      get: async (key) => {
        if (key === "active:123") return requestId;
        if (key === `scan:${requestId}`) return "123";
        if (key === `created:${requestId}`) return String(Date.now() - 16 * 60_000);
        if (key === `request:${requestId}`) return "123";
        return null;
      },
      delete: async () => {},
    },
    LOGIN_STATE: {
      idFromName: (name) => name,
      get: () => ({
        fetch: async (url) => {
          const path = new URL(url).pathname;
          if (path === "/clear") clearedLoginState = true;
          return new Response(JSON.stringify(
            path === "/phase" ? { phase: "busy" } : { ok: true }
          ), { status: 200 });
        },
      }),
    },
    USER_STATE: {
      idFromName: (name) => name,
      get: () => ({
        fetch: async () => new Response(JSON.stringify({ ok: true }), { status: 200 }),
      }),
    },
  };

  try {
    const response = await worker.fetch(
      new Request("https://worker.test/telegram/webhook", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          "x-telegram-bot-api-secret-token": "webhook-secret",
        },
        body: JSON.stringify({
          update_id: 3,
          message: {
            message_id: 11,
            chat: { id: 123, type: "private" },
            from: { id: 123 },
            text: "Board Monitor message while scan waits in GitHub queue",
          },
        }),
      }),
      env,
    );
    assert.equal(response.status, 200);
    assert.equal(clearedLoginState, false);
    assert.equal(boardQueue.updates.length, 1);
  } finally {
    globalThis.fetch = originalFetch;
  }
});


test("cancel without an active scanner request is handled by the scanner, not Board Monitor", async () => {
  const boardQueue = makeBoardQueue();
  const telegramCalls = [];
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (url, options = {}) => {
    const target = String(url);
    if (target.startsWith("https://board.test/")) {
      throw new Error("Board Monitor updates must use the Durable Object queue");
      return new Response(JSON.stringify({ ok: true }), { status: 200 });
    }
    if (target.includes("api.telegram.org")) {
      telegramCalls.push(JSON.parse(options.body));
      return new Response(JSON.stringify({ ok: true, result: true }), { status: 200 });
    }
    throw new Error(`Unexpected fetch target: ${target}`);
  };

  const env = {
    TELEGRAM_WEBHOOK_SECRET: "webhook-secret",
    BOT_TOKEN: "test-token",
    SCAN_STATE: { get: async () => null, delete: async () => {} },
    USER_STATE: {
      idFromName: (name) => name,
      get: () => ({
        fetch: async () => new Response(JSON.stringify({ active: null }), { status: 200 }),
      }),
    },
  };

  try {
    const response = await worker.fetch(
      new Request("https://worker.test/telegram/webhook", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          "x-telegram-bot-api-secret-token": "webhook-secret",
        },
        body: JSON.stringify({
          update_id: 4,
          message: {
            message_id: 12,
            chat: { id: 123, type: "private" },
            from: { id: 123 },
            text: "/cancel",
          },
        }),
      }),
      env,
    );
    assert.equal(response.status, 200);
    assert.equal(boardQueue.updates.length, 0);
    assert.equal(telegramCalls.length, 1);
    assert.match(telegramCalls[0].text, /Tidak ada proses scan/);
  } finally {
    globalThis.fetch = originalFetch;
  }
});


test("heartbeat stops a runner that lost its per-user lease and refreshes active KV pointers", async () => {
  const requestId = "cccccccc-cccc-4ccc-8ccc-cccccccccccc";
  let leaseOk = false;
  const writes = [];
  const env = {
    INTERNAL_SECRET: "runner-secret",
    SCAN_STATE: {
      get: async (key) => {
        if (key === `request:${requestId}`) return "123";
        if (key === "active:123") return requestId;
        if (key === `owner:${requestId}`) return "123";
        return null;
      },
      put: async (key, value, options) => writes.push({ key, value, options }),
    },
    USER_STATE: {
      idFromName: (name) => name,
      get: () => ({
        fetch: async () => new Response(JSON.stringify({ ok: leaseOk }), { status: 200 }),
      }),
    },
  };

  const sendHeartbeat = () => worker.fetch(
    new Request("https://worker.test/internal/heartbeat", {
      method: "POST",
      headers: {
        "content-type": "application/json",
        "x-internal-secret": "runner-secret",
      },
      body: JSON.stringify({ request_id: requestId }),
    }),
    env,
  );

  const lostLease = await sendHeartbeat();
  assert.equal(lostLease.status, 409);
  assert.equal(writes.length, 0);

  leaseOk = true;
  const renewedLease = await sendHeartbeat();
  assert.equal(renewedLease.status, 200);
  assert.deepEqual(
    writes.map((item) => item.key).sort(),
    [
      `active:123`,
      `heartbeat:${requestId}`,
      `owner:${requestId}`,
      `request:${requestId}`,
    ].sort(),
  );
  assert.ok(writes.every((item) => item.options.expirationTtl > 0));
});


test("cancel still clears a known request when the per-user Durable Object is unavailable", async () => {
  const requestId = "dddddddd-dddd-4ddd-8ddd-dddddddddddd";
  const deleted = [];
  const telegramCalls = [];
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (url, options = {}) => {
    const target = String(url);
    if (target.includes("api.telegram.org")) {
      telegramCalls.push(JSON.parse(options.body));
      return new Response(JSON.stringify({ ok: true, result: true }), { status: 200 });
    }
    throw new Error(`Unexpected fetch target: ${target}`);
  };

  const env = {
    TELEGRAM_WEBHOOK_SECRET: "webhook-secret",
    BOT_TOKEN: "test-token",
    SCAN_STATE: {
      get: async (key) => {
        if (key === "active:123") return requestId;
        if (key === `heartbeat:${requestId}`) return String(Date.now());
        if (key === `request:${requestId}`) return "123";
        if (key === `owner:${requestId}`) return "123";
        return null;
      },
      delete: async (key) => { deleted.push(key); },
    },
    LOGIN_STATE: {
      idFromName: (name) => name,
      get: () => ({
        fetch: async (url) => new Response(JSON.stringify(
          new URL(url).pathname === "/phase" ? { phase: "busy" } : { ok: true }
        ), { status: 200 }),
      }),
    },
    USER_STATE: {
      idFromName: (name) => name,
      get: () => ({ fetch: async () => { throw new Error("Durable Object temporarily unavailable"); } }),
    },
  };

  try {
    const response = await worker.fetch(
      new Request("https://worker.test/telegram/webhook", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          "x-telegram-bot-api-secret-token": "webhook-secret",
        },
        body: JSON.stringify({
          update_id: 5,
          message: {
            message_id: 13,
            chat: { id: 123, type: "private" },
            from: { id: 123 },
            text: "/cancel",
          },
        }),
      }),
      env,
    );
    assert.equal(response.status, 200);
    assert.ok(deleted.includes("active:123"));
    assert.equal(telegramCalls.length, 1);
    assert.match(telegramCalls[0].text, /proses scan\/login milikmu dihentikan/);
  } finally {
    globalThis.fetch = originalFetch;
  }
});


test("/clearall recovers and clears a lease even when its KV active pointer is missing", async () => {
  const requestId = "ffffffff-ffff-4fff-8fff-ffffffffffff";
  const deleted = [];
  const telegramCalls = [];
  let clearedLoginState = false;
  let releasedLease = false;
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (url, options = {}) => {
    const target = String(url);
    if (target.includes("api.telegram.org")) {
      telegramCalls.push(JSON.parse(options.body));
      return new Response(JSON.stringify({ ok: true, result: true }), { status: 200 });
    }
    throw new Error(`Unexpected fetch target: ${target}`);
  };
  const env = {
    TELEGRAM_WEBHOOK_SECRET: "webhook-secret",
    BOT_TOKEN: "test-token",
    SCAN_STATE: {
      get: async (key) => {
        if (key === "active:123") return null;
        if (key === `owner:${requestId}`) return "123";
        if (key === `request:${requestId}`) return "123";
        return null;
      },
      delete: async (key) => { deleted.push(key); },
    },
    LOGIN_STATE: {
      idFromName: (name) => name,
      get: () => ({
        fetch: async (url) => {
          if (new URL(url).pathname === "/clear") clearedLoginState = true;
          return new Response(JSON.stringify({ ok: true }), { status: 200 });
        },
      }),
    },
    USER_STATE: {
      idFromName: (name) => name,
      get: () => ({
        fetch: async (url) => {
          const path = new URL(url).pathname;
          if (path === "/state") {
            return new Response(JSON.stringify({
              active: { request_id: requestId, expires_at: Date.now() + 60_000 },
            }), { status: 200 });
          }
          if (path === "/release") releasedLease = true;
          return new Response(JSON.stringify({ released: true }), { status: 200 });
        },
      }),
    },
  };

  try {
    const response = await worker.fetch(
      new Request("https://worker.test/telegram/webhook", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          "x-telegram-bot-api-secret-token": "webhook-secret",
        },
        body: JSON.stringify({
          update_id: 7,
          message: {
            message_id: 15,
            chat: { id: 123, type: "private" },
            from: { id: 123 },
            text: "/clearall",
          },
        }),
      }),
      env,
    );
    assert.equal(response.status, 200);
    assert.equal(clearedLoginState, true);
    assert.equal(releasedLease, true);
    assert.ok(deleted.includes(`owner:${requestId}`));
    assert.equal(telegramCalls.length, 1);
    assert.match(telegramCalls[0].text, /Semua proses scan\/login milikmu dihentikan/);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("a valid Durable Object lease prevents false stale cleanup during a KV heartbeat gap", async () => {
  const requestId = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee";
  const boardQueue = makeBoardQueue();
  let clearedLoginState = false;
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (url, options = {}) => {
    const target = String(url);
    if (target.startsWith("https://board.test/")) {
      throw new Error("Board Monitor updates must use the Durable Object queue");
      return new Response(JSON.stringify({ ok: true }), { status: 200 });
    }
    throw new Error(`Unexpected fetch target: ${target}`);
  };

  const env = {
    TELEGRAM_WEBHOOK_SECRET: "webhook-secret",
    BOARD_MONITOR_QUEUE: boardQueue.binding,
    SCAN_STATE: {
      get: async (key) => {
        if (key === "active:123") return requestId;
        if (key === `owner:${requestId}`) return "123";
        if (key === `request:${requestId}`) return "123";
        if (key === `heartbeat:${requestId}`) return String(Date.now() - 120_000);
        if (key === `created:${requestId}`) return String(Date.now() - 20 * 60_000);
        return null;
      },
      delete: async () => {},
    },
    LOGIN_STATE: {
      idFromName: (name) => name,
      get: () => ({
        fetch: async (url) => {
          const path = new URL(url).pathname;
          if (path === "/clear") clearedLoginState = true;
          return new Response(JSON.stringify(
            path === "/phase" ? { phase: "busy" } : { ok: true }
          ), { status: 200 });
        },
      }),
    },
    USER_STATE: {
      idFromName: (name) => name,
      get: () => ({
        fetch: async (url) => {
          const path = new URL(url).pathname;
          return new Response(JSON.stringify(
            path === "/state"
              ? { active: { request_id: requestId, expires_at: Date.now() + 60_000 } }
              : { released: true }
          ), { status: 200 });
        },
      }),
    },
  };

  try {
    const response = await worker.fetch(
      new Request("https://worker.test/telegram/webhook", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          "x-telegram-bot-api-secret-token": "webhook-secret",
        },
        body: JSON.stringify({
          update_id: 6,
          message: {
            message_id: 14,
            chat: { id: 123, type: "private" },
            from: { id: 123 },
            text: "Still running while KV heartbeat is stale",
          },
        }),
      }),
      env,
    );
    assert.equal(response.status, 200);
    assert.equal(clearedLoginState, false);
    assert.equal(boardQueue.updates.length, 1);
  } finally {
    globalThis.fetch = originalFetch;
  }
});


test("Board Monitor queue deduplicates updates, leases in order, and requires a matching ack token", async () => {
  const { ctx, storage } = makeContext();
  const queue = new BoardMonitorQueue(ctx, {});
  const update = { update_id: 9001, message: { text: "private payload" } };
  const enqueue = () => queue.fetch(new Request("https://queue.test/enqueue", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ update }),
  }));
  const first = await enqueue();
  assert.deepEqual(await first.json(), {
    queued: true,
    duplicate: false,
    key: "item:0000000000000001",
  });
  assert.deepEqual(await (await enqueue()).json(), { queued: false, duplicate: true });

  const claimRequest = () => queue.fetch(new Request("https://queue.test/claim", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ lease_seconds: 300 }),
  }));
  const claimed = await (await claimRequest()).json();
  assert.equal(claimed.item.update_id, 9001);
  assert.deepEqual(claimed.item.update, update);
  assert.equal(typeof claimed.item.lease_token, "string");
  assert.deepEqual(await (await claimRequest()).json(), { item: null });

  const wrongAck = await queue.fetch(new Request("https://queue.test/ack", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ key: claimed.item.key, lease_token: "wrong-token" }),
  }));
  assert.equal(wrongAck.status, 409);

  const correctAck = await queue.fetch(new Request("https://queue.test/ack", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      key: claimed.item.key,
      lease_token: claimed.item.lease_token,
    }),
  }));
  assert.deepEqual(await correctAck.json(), { acked: true });
  assert.deepEqual(await (await claimRequest()).json(), { item: null });
  assert.equal(storage.values.has(claimed.item.key), false);
});


test("Board Monitor queue redelivers an expired lease and rejects malformed acknowledgements", async () => {
  const { ctx, storage } = makeContext();
  const queue = new BoardMonitorQueue(ctx, {});
  await queue.fetch(new Request("https://queue.test/enqueue", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ update: { update_id: 9002, message: { text: "retry" } } }),
  }));
  const claim = async () => (await queue.fetch(new Request("https://queue.test/claim", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ lease_seconds: 30 }),
  }))).json();
  const first = await claim();
  const stored = storage.values.get(first.item.key);
  stored.lease_until = Date.now() - 1;
  storage.values.set(first.item.key, stored);
  const retry = await claim();
  assert.equal(retry.item.update_id, 9002);
  assert.equal(retry.item.attempts, 2);
  const malformed = await queue.fetch(new Request("https://queue.test/ack", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ key: "bad-key", lease_token: retry.item.lease_token }),
  }));
  assert.equal(malformed.status, 400);
});


test("Worker protects queue claim and acknowledgement endpoints with the queue secret", async () => {
  const { binding } = makeBoardQueue();
  const env = { BOARD_MONITOR_QUEUE: binding, BOARD_MONITOR_QUEUE_SECRET: "queue-secret" };
  const response = await worker.fetch(new Request("https://worker.test/internal/queue/claim", {
    method: "POST",
    headers: { "content-type": "application/json", "x-suite-queue-secret": "wrong" },
    body: JSON.stringify({}),
  }), env);
  assert.equal(response.status, 403);
});


test("Board Monitor queue dead-letters poison updates without retaining message content", async () => {
  const { ctx, storage } = makeContext();
  const queue = new BoardMonitorQueue(ctx, {});
  await queue.fetch(new Request("https://queue.test/enqueue", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      update: { update_id: 9010, message: { text: "private content must not enter dead letter" } },
    }),
  }));

  for (let attempt = 0; attempt < 20; attempt += 1) {
    const response = await queue.fetch(new Request("https://queue.test/claim", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ lease_seconds: 30 }),
    }));
    const result = await response.json();
    assert.equal(result.item.attempts, attempt + 1);
    const stored = storage.values.get(result.item.key);
    stored.lease_until = Date.now() - 1;
    storage.values.set(result.item.key, stored);
  }

  const exhausted = await queue.fetch(new Request("https://queue.test/claim", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({}),
  }));
  assert.deepEqual(await exhausted.json(), { item: null, discarded: true });

  const dead = await queue.fetch(new Request("https://queue.test/dead", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: "{}",
  }));
  const deadBody = await dead.json();
  assert.equal(deadBody.items.length, 1);
  assert.equal(deadBody.items[0].update_id, 9010);
  assert.equal(deadBody.items[0].attempts, 20);
  assert.equal(JSON.stringify(deadBody).includes("private content"), false);

  const stats = await queue.fetch(new Request("https://queue.test/stats", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: "{}",
  }));
  assert.deepEqual(await stats.json(), { pending: 0, dead_lettered: 1 });
});
