import test from "node:test";
import assert from "node:assert/strict";

import worker, { LoginState, UserState } from "../src/index.js";

class MockStorage {
  constructor() {
    this.values = new Map();
    this.alarm = null;
  }

  async get(key) { return this.values.get(key); }
  async put(key, value) { this.values.set(key, value); }
  async delete(key) { return this.values.delete(key); }
  async setAlarm(value) { this.alarm = value; }
  async deleteAlarm() { this.alarm = null; }

  async transaction(callback) {
    const txn = {
      get: async (key) => this.values.get(key),
      put: async (key, value) => { this.values.set(key, value); },
      delete: async (key) => { this.values.delete(key); },
    };
    return callback(txn);
  }
}

function makeContext() {
  const storage = new MockStorage();
  return { storage, ctx: { storage } };
}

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
      body: JSON.stringify({ request_id: requestId, rate_window: 456, max_scans: 5 }),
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
