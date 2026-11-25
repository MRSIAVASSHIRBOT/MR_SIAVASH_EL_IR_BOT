import test from "node:test";
import assert from "node:assert/strict";
import worker, {
  constantTimeEqual,
  parseTelegramCommand,
  classifyTelegramDeliveryResponse,
  retryDelaySeconds,
} from "../cloudflare/worker.js";

const bridgeEnv = {
  TELEGRAM_BOT_TOKEN: "test-token",
  TELEGRAM_WEBHOOK_SECRET: "expected-secret-value-with-at-least-32-chars",
  TELEGRAM_WEBHOOK_URL: "https://edge.example.test/telegram/webhook",
  QUEUE_ENCRYPTION_KEY: "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
  BRIDGE_SHARED_SECRET: "this-is-a-test-bridge-secret-with-more-than-32-chars",
  ALLOWED_TELEGRAM_USER_ID: "123456789",
  HUB_CLIENT_ID: "3a1c9d72-6f84-4b35-9e21-7d0c8a6f4b52",
  DB: { prepare() { throw new Error("DB must not be accessed before bridge authentication"); } },
};

function updateOnlyDb({ missingSchemaTable = null } = {}) {
  const queries = [];
  return {
    queries,
    prepare(sql) {
      return {
        first: async () => {
          queries.push(sql);
          if (sql.includes("SELECT 1 AS ok")) return { ok: 1 };
          if (missingSchemaTable && sql.includes(`FROM ${missingSchemaTable}`)) {
            throw new Error("D1 schema is incomplete");
          }
          return null;
        },
        bind(...values) {
          return {
            first: async () => {
              if (sql.includes("SELECT 1 AS ok")) return { ok: 1 };
              if (sql.includes("INSERT INTO telegram_processed_updates")) return { update_id: values[0] };
              return null;
            },
            run: async () => ({ success: true }),
          };
        },
      };
    },
  };
}


function businessTestDb(seedConnection = null) {
  const state = { connection: seedConnection, updateStates: new Map(), queries: [] };
  return {
    state,
    prepare(sql) {
      let values = [];
      return {
        bind(...args) {
          values = args;
          return this;
        },
        async first() {
          state.queries.push(sql);
          if (sql.includes("INSERT INTO telegram_processed_updates")) {
            state.updateStates.set(Number(values[0]), "processing");
            return { update_id: Number(values[0]) };
          }
          if (sql.includes("SELECT state FROM telegram_processed_updates")) {
            return { state: state.updateStates.get(Number(values[0])) || null };
          }
          if (sql.includes("FROM telegram_business_connections")) {
            const connection = state.connection;
            if (
              connection
              && connection.connectionIdHash === values[0]
              && connection.ownerUserId === Number(values[1])
            ) {
              return {
                is_enabled: connection.isEnabled,
                can_read_messages: connection.canReadMessages,
                can_reply: connection.canReply,
              };
            }
          }
          return null;
        },
        async run() {
          state.queries.push(sql);
          if (sql.includes("INSERT INTO telegram_business_connections")) {
            state.connection = {
              connectionIdHash: values[0],
              ownerUserId: Number(values[1]),
              isEnabled: Number(values[2]),
              canReadMessages: Number(values[3]),
              canReply: Number(values[4]),
            };
          } else if (sql.includes("SET state='sending'")) {
            state.updateStates.set(Number(values[0]), "sending");
          } else if (sql.includes("SET state='done'")) {
            state.updateStates.set(Number(values[0]), "done");
          }
          return { success: true, meta: { changes: 1 } };
        },
      };
    },
  };
}

function telegramOnlyEnv(DB = updateOnlyDb()) {
  return {
    TELEGRAM_BOT_TOKEN: "test-token",
    TELEGRAM_WEBHOOK_SECRET: bridgeEnv.TELEGRAM_WEBHOOK_SECRET,
    TELEGRAM_WEBHOOK_URL: bridgeEnv.TELEGRAM_WEBHOOK_URL,
    ALLOWED_TELEGRAM_USER_ID: "123456789",
    DB,
  };
}

test("compares webhook secrets without ordinary string equality", () => {
  assert.equal(constantTimeEqual("secret-value", "secret-value"), true);
  assert.equal(constantTimeEqual("secret-value", "secret-valuf"), false);
  assert.equal(constantTimeEqual("", ""), true);
  assert.equal(constantTimeEqual("a", "longer"), false);
});

test("parses Telegram commands and bot suffixes", () => {
  assert.deepEqual(parseTelegramCommand("/status@my_bot"), { command: "/status", args: [] });
  assert.deepEqual(parseTelegramCommand("/pair abc def"), { command: "/pair", args: ["abc", "def"] });
  assert.deepEqual(parseTelegramCommand("ordinary message"), { command: "", args: [] });
  assert.deepEqual(parseTelegramCommand(""), { command: "", args: [] });
});

test("health endpoint returns a minimal non-sensitive response", async () => {
  const response = await worker.fetch(new Request("https://worker.example/health"), {});
  assert.equal(response.status, 200);
  assert.deepEqual(await response.json(), {
    status: "ok",
    service: "mr-siavash-el-ir-bot-edge",
  });
});

test("webhook rejects requests with an invalid Telegram secret token", async () => {
  const response = await worker.fetch(new Request("https://worker.example/telegram/webhook", {
    method: "POST",
    headers: { "content-type": "application/json", "X-Telegram-Bot-Api-Secret-Token": "wrong-secret" },
    body: JSON.stringify({ update_id: 1, message: { text: "/start" } }),
  }), bridgeEnv);
  assert.equal(response.status, 403);
  assert.deepEqual(await response.json(), { error: "unauthorized" });
});

test("bridge endpoints reject unsigned requests before touching D1", async () => {
  const response = await worker.fetch(new Request("https://worker.example/bridge/pull", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: "{}",
  }), bridgeEnv);
  assert.equal(response.status, 401);
  assert.deepEqual(await response.json(), { error: "unauthorized" });
});

test("webhook fails closed when Telegram credentials are missing", async () => {
  const response = await worker.fetch(new Request("https://worker.example/telegram/webhook", {
    method: "POST",
    headers: { "content-type": "application/json", "X-Telegram-Bot-Api-Secret-Token": "expected-secret-value-with-at-least-32-chars" },
    body: JSON.stringify({ update_id: 2, message: { text: "/start" } }),
  }), { ...bridgeEnv, TELEGRAM_BOT_TOKEN: undefined });
  assert.equal(response.status, 503);
  assert.deepEqual(await response.json(), { error: "service_not_configured" });
});

test("cloud webhook registration is owner-secret protected and pins the approved URL", async () => {
  const previousFetch = globalThis.fetch;
  const calls = [];
  globalThis.fetch = async (url, options) => {
    calls.push({ url, payload: JSON.parse(options.body) });
    const result = url.endsWith("/setWebhook")
      ? true
      : { url: bridgeEnv.TELEGRAM_WEBHOOK_URL, pending_update_count: 0 };
    return new Response(JSON.stringify({ ok: true, result }), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  };
  try {
    const response = await worker.fetch(new Request("https://worker.example/admin/register-webhook", {
      method: "POST",
      headers: { Authorization: "Bearer one-time-setup-secret-that-is-at-least-32-chars" },
    }), {
      ...bridgeEnv,
      WEBHOOK_SETUP_SECRET: "one-time-setup-secret-that-is-at-least-32-chars",
    });
    assert.equal(response.status, 200);
    assert.deepEqual(await response.json(), {
      ok: true,
      webhook_registered: true,
      webhook_url: bridgeEnv.TELEGRAM_WEBHOOK_URL,
      pending_update_count: 0,
    });
    assert.equal(calls.length, 2);
    assert.equal(calls[0].url.endsWith("/setWebhook"), true);
    assert.equal(calls[0].payload.secret_token, bridgeEnv.TELEGRAM_WEBHOOK_SECRET);
    assert.equal(calls[0].payload.drop_pending_updates, false);
    assert.deepEqual(calls[0].payload.allowed_updates, ["message", "business_connection", "business_message"]);
    assert.equal(calls[1].url.endsWith("/getWebhookInfo"), true);
  } finally {
    globalThis.fetch = previousFetch;
  }
});

test("cloud webhook registration rejects invalid setup credentials without contacting Telegram", async () => {
  const previousFetch = globalThis.fetch;
  let called = false;
  globalThis.fetch = async () => {
    called = true;
    throw new Error("Telegram must not be contacted");
  };
  try {
    const response = await worker.fetch(new Request("https://worker.example/admin/register-webhook", {
      method: "POST",
      headers: { Authorization: "Bearer wrong-setup-secret" },
    }), {
      ...bridgeEnv,
      WEBHOOK_SETUP_SECRET: "one-time-setup-secret-that-is-at-least-32-chars",
    });
    assert.equal(response.status, 401);
    assert.deepEqual(await response.json(), { error: "unauthorized" });
    assert.equal(called, false);
  } finally {
    globalThis.fetch = previousFetch;
  }
});

test("cloud Telegram commands work without any local Bridge secrets", async () => {
  const previousFetch = globalThis.fetch;
  let sentMessage = null;
  globalThis.fetch = async (_url, options) => {
    sentMessage = JSON.parse(options.body);
    return new Response(JSON.stringify({ ok: true, result: {} }), { status: 200 });
  };
  try {
    const response = await worker.fetch(new Request("https://worker.example/telegram/webhook", {
      method: "POST",
      headers: {
        "content-type": "application/json",
        "X-Telegram-Bot-Api-Secret-Token": bridgeEnv.TELEGRAM_WEBHOOK_SECRET,
      },
      body: JSON.stringify({
        update_id: 3,
        message: {
          from: { id: 123456789 },
          chat: { id: 123456789, type: "private" },
          text: "/start",
        },
      }),
    }), telegramOnlyEnv());
    assert.equal(response.status, 200);
    assert.match(sentMessage.text, /ربات MR_SIAVASH_EL_IR_BOT آماده است/);
  } finally {
    globalThis.fetch = previousFetch;
  }
});

test("/help lists each supported command exactly once", async () => {
  const previousFetch = globalThis.fetch;
  let sentMessage = null;
  globalThis.fetch = async (_url, options) => {
    sentMessage = JSON.parse(options.body);
    return new Response(JSON.stringify({ ok: true, result: {} }), { status: 200 });
  };
  try {
    const response = await worker.fetch(new Request("https://worker.example/telegram/webhook", {
      method: "POST",
      headers: {
        "content-type": "application/json",
        "X-Telegram-Bot-Api-Secret-Token": bridgeEnv.TELEGRAM_WEBHOOK_SECRET,
      },
      body: JSON.stringify({
        update_id: 5,
        message: {
          from: { id: 123456789 },
          chat: { id: 123456789, type: "private" },
          text: "/help",
        },
      }),
    }), telegramOnlyEnv());
    assert.equal(response.status, 200);
    assert.ok(sentMessage);
    const taskResultEntries = sentMessage.text.split("\n").filter((line) => line.startsWith("/taskresult "));
    assert.equal(taskResultEntries.length, 1);
    assert.ok(sentMessage.text.includes("/task TYPE | DESCRIPTION"));
    assert.ok(sentMessage.text.includes("/taskresult UUID"));
  } finally {
    globalThis.fetch = previousFetch;
  }
});

test("Hub commands fail gracefully when the optional Bridge is offline or unconfigured", async () => {
  const previousFetch = globalThis.fetch;
  let sentMessage = null;
  globalThis.fetch = async (_url, options) => {
    sentMessage = JSON.parse(options.body);
    return new Response(JSON.stringify({ ok: true, result: {} }), { status: 200 });
  };
  try {
    const response = await worker.fetch(new Request("https://worker.example/telegram/webhook", {
      method: "POST",
      headers: {
        "content-type": "application/json",
        "X-Telegram-Bot-Api-Secret-Token": bridgeEnv.TELEGRAM_WEBHOOK_SECRET,
      },
      body: JSON.stringify({
        update_id: 4,
        message: {
          from: { id: 123456789 },
          chat: { id: 123456789, type: "private" },
          text: "/status",
        },
      }),
    }), telegramOnlyEnv());
    assert.equal(response.status, 200);
    assert.match(sentMessage.text, /اتصال HUB هنوز پیکربندی نشده است/);
  } finally {
    globalThis.fetch = previousFetch;
  }
});


test("/pairinfo formats the Telegram identity details as separate lines", async () => {
  const previousFetch = globalThis.fetch;
  let sentMessage = null;
  globalThis.fetch = async (_url, options) => {
    sentMessage = JSON.parse(options.body);
    return new Response(JSON.stringify({ ok: true, result: {} }), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  };
  const env = {
    ...bridgeEnv,
    DB: {
      prepare() {
        return {
          bind(...values) {
            return {
              first: async () => ({ update_id: values[0] }),
              run: async () => ({ success: true }),
            };
          },
        };
      },
    },
  };
  try {
    const response = await worker.fetch(new Request("https://worker.example/telegram/webhook", {
      method: "POST",
      headers: {
        "content-type": "application/json",
        "X-Telegram-Bot-Api-Secret-Token": bridgeEnv.TELEGRAM_WEBHOOK_SECRET,
      },
      body: JSON.stringify({
        update_id: 99,
        message: {
          from: { id: 123456789 },
          chat: { id: 123456789, type: "private" },
          text: "/pairinfo",
        },
      }),
    }), env);
    assert.equal(response.status, 200);
    assert.ok(sentMessage);
    assert.match(sentMessage.text, /\n/);
    assert.equal(sentMessage.text.includes("\\n"), false);
  } finally {
    globalThis.fetch = previousFetch;
  }
});



test("Business connection updates are owner-scoped and Business messages reply through the validated connection", async () => {
  const previousFetch = globalThis.fetch;
  const DB = businessTestDb();
  const sent = [];
  globalThis.fetch = async (url, options) => {
    sent.push({ url: String(url), payload: JSON.parse(options.body) });
    return new Response(JSON.stringify({ ok: true, result: { message_id: 100 } }), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  };
  try {
    const env = {
      ...telegramOnlyEnv(DB),
      BUSINESS_ALLOWED_CHAT_IDS: "222222222",
    };
    const connected = await worker.fetch(new Request("https://worker.example/telegram/webhook", {
      method: "POST",
      headers: {
        "content-type": "application/json",
        "X-Telegram-Bot-Api-Secret-Token": bridgeEnv.TELEGRAM_WEBHOOK_SECRET,
      },
      body: JSON.stringify({
        update_id: 8001,
        business_connection: {
          id: "business-connection-secret",
          user: { id: 123456789 },
          is_enabled: true,
          rights: { can_read_messages: true, can_reply: true },
        },
      }),
    }), env);
    assert.equal(connected.status, 200);
    assert.equal(DB.state.connection.ownerUserId, 123456789);
    assert.equal(DB.state.connection.isEnabled, 1);
    assert.equal(DB.state.connection.canReadMessages, 1);
    assert.equal(DB.state.connection.canReply, 1);
    assert.notEqual(DB.state.connection.connectionIdHash, "business-connection-secret");

    const message = await worker.fetch(new Request("https://worker.example/telegram/webhook", {
      method: "POST",
      headers: {
        "content-type": "application/json",
        "X-Telegram-Bot-Api-Secret-Token": bridgeEnv.TELEGRAM_WEBHOOK_SECRET,
      },
      body: JSON.stringify({
        update_id: 8002,
        business_message: {
          business_connection_id: "business-connection-secret",
          from: { id: 222222222, is_bot: false },
          chat: { id: 222222222, type: "private" },
          text: "/start",
        },
      }),
    }), env);

    assert.equal(message.status, 200);
    assert.equal(sent.length, 1);
    assert.equal(sent[0].payload.chat_id, 222222222);
    assert.equal(sent[0].payload.business_connection_id, "business-connection-secret");
    assert.match(sent[0].payload.text, /اتصال Business فعال است/);
  } finally {
    globalThis.fetch = previousFetch;
  }
});

test("Business messages are ignored unless the recipient chat is allowlisted and reply rights are active", async () => {
  const previousFetch = globalThis.fetch;
  const digest = await crypto.subtle.digest(
    "SHA-256",
    new TextEncoder().encode("any-connection"),
  );
  const connectionIdHash = Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
  const DB = businessTestDb({
    connectionIdHash,
    ownerUserId: 123456789,
    isEnabled: 1,
    canReadMessages: 1,
    canReply: 0,
  });
  let sendAttempts = 0;
  globalThis.fetch = async () => {
    sendAttempts += 1;
    return new Response(JSON.stringify({ ok: true, result: { message_id: 101 } }), { status: 200 });
  };
  try {
    const response = await worker.fetch(new Request("https://worker.example/telegram/webhook", {
      method: "POST",
      headers: {
        "content-type": "application/json",
        "X-Telegram-Bot-Api-Secret-Token": bridgeEnv.TELEGRAM_WEBHOOK_SECRET,
      },
      body: JSON.stringify({
        update_id: 8003,
        business_message: {
          business_connection_id: "any-connection",
          from: { id: 222222222, is_bot: false },
          chat: { id: 222222222, type: "private" },
          text: "/help",
        },
      }),
    }), {
      ...telegramOnlyEnv(DB),
      BUSINESS_ALLOWED_CHAT_IDS: "222222222",
    });
    assert.equal(response.status, 200);
    assert.equal(sendAttempts, 0);
  } finally {
    globalThis.fetch = previousFetch;
  }
});

test("Business connection updates from another account cannot activate this owner's Business route", async () => {
  const DB = businessTestDb();
  const response = await worker.fetch(new Request("https://worker.example/telegram/webhook", {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "X-Telegram-Bot-Api-Secret-Token": bridgeEnv.TELEGRAM_WEBHOOK_SECRET,
    },
    body: JSON.stringify({
      update_id: 8004,
      business_connection: {
        id: "other-users-connection",
        user: { id: 999999999 },
        is_enabled: true,
        rights: { can_read_messages: true, can_reply: true },
      },
    }),
  }), telegramOnlyEnv(DB));
  assert.equal(response.status, 200);
  assert.equal(DB.state.connection, null);
});


test("/ready checks Telegram edge readiness without requiring the optional Bridge", async () => {
  const live = await worker.fetch(new Request("https://worker.example/health"), {});
  assert.equal(live.status, 200);
  const unconfigured = await worker.fetch(new Request("https://worker.example/ready"), {});
  assert.equal(unconfigured.status, 503);
  assert.deepEqual(await unconfigured.json(), {
    status: "not_ready",
    service: "mr-siavash-el-ir-bot-edge",
  });
  const readyEnv = telegramOnlyEnv();
  const ready = await worker.fetch(new Request("https://worker.example/ready"), readyEnv);
  assert.equal(ready.status, 200);
  assert.deepEqual(await ready.json(), {
    status: "ready",
    service: "mr-siavash-el-ir-bot-edge",
  });
  assert.equal(readyEnv.DB.queries.filter((query) => query.includes("LIMIT 0")).length, 7);
});


test("/ready rejects an incomplete D1 schema without exposing the failed probe", async () => {
  const response = await worker.fetch(
    new Request("https://worker.example/ready"),
    telegramOnlyEnv(updateOnlyDb({ missingSchemaTable: "telegram_business_connections" })),
  );
  assert.equal(response.status, 503);
  const body = await response.json();
  assert.deepEqual(body, {
    status: "not_ready",
    service: "mr-siavash-el-ir-bot-edge",
  });
  assert.doesNotMatch(JSON.stringify(body), /telegram_delivery_reviews|schema|migration/i);
});

test("Telegram edge readiness is unaffected by malformed optional Bridge configuration", async () => {
  const response = await worker.fetch(new Request("https://worker.example/ready"), {
    ...telegramOnlyEnv(),
    QUEUE_ENCRYPTION_KEY: "not-a-valid-32-byte-base64url-key",
  });
  assert.equal(response.status, 200);
  assert.deepEqual(await response.json(), {
    status: "ready",
    service: "mr-siavash-el-ir-bot-edge",
  });
});

function monitoringDb({ fail = false } = {}) {
  const queries = [];
  return {
    queries,
    prepare(sql) {
      return {
        all: async () => {
          queries.push(sql);
          if (fail) throw new Error("database unavailable");
          if (sql.includes("FROM telegram_jobs GROUP BY state")) {
            return { results: [
              { state: "pending", count: 2 },
              { state: "delivery_unknown", count: 1 },
              { state: "done", count: 5 },
            ] };
          }
          if (sql.includes("FROM telegram_processed_updates GROUP BY state")) {
            return { results: [
              { state: "processing", count: 1 },
              { state: "done", count: 10 },
            ] };
          }
          if (sql.includes("FROM telegram_delivery_attempts")) {
            return { results: [
              { outcome: "delivered", count: 5, avg_duration_seconds: 0.42 },
              { outcome: "ambiguous", count: 1, avg_duration_seconds: 0 },
              { outcome: "started", count: 1, avg_duration_seconds: null },
            ] };
          }
          throw new Error("unexpected monitoring query");
        },
      };
    },
  };
}

test("authenticated monitoring endpoint returns only bounded aggregate metrics", async () => {
  const secret = "monitoring-read-secret-that-is-at-least-32-characters";
  const DB = monitoringDb();
  const response = await worker.fetch(new Request("https://worker.example/admin/metrics", {
    headers: { Authorization: `Bearer ${secret}` },
  }), { MONITORING_READ_SECRET: secret, DB });
  assert.equal(response.status, 200);
  const body = await response.json();
  assert.equal(body.status, "ok");
  assert.equal(body.service, "mr-siavash-el-ir-bot-edge");
  assert.equal(body.window_seconds, 86400);
  assert.deepEqual(body.queues.jobs_by_state, {
    pending: 2, leased: 0, sending: 0, delivery_unknown: 1, done: 5, failed: 0, expired: 0,
  });
  assert.deepEqual(body.queues.updates_by_state, {
    processing: 1, retry: 0, sending: 0, delivery_unknown: 0, done: 10, failed: 0, expired: 0,
  });
  assert.deepEqual(body.delivery_attempts_24h.by_outcome.delivered, {
    count: 5, average_duration_seconds: 0.42,
  });
  assert.deepEqual(body.delivery_attempts_24h.by_outcome.ambiguous, {
    count: 1, average_duration_seconds: 0,
  });
  assert.deepEqual(body.delivery_attempts_24h.by_outcome.rejected, {
    count: 0, average_duration_seconds: null,
  });
  assert.equal(DB.queries.length, 3);
  assert.ok(DB.queries.every((sql) => !/chat_id|telegram_user_id|payload_ciphertext|resource_id/i.test(sql)));
  const serialized = JSON.stringify(body);
  assert.doesNotMatch(serialized, /chat_id|telegram_user_id|payload_ciphertext|resource_id|secret/i);
});

test("monitoring endpoint fails closed before database access without its own valid bearer secret", async () => {
  let touched = false;
  const DB = { prepare() { touched = true; throw new Error("must not query"); } };
  const missing = await worker.fetch(
    new Request("https://worker.example/admin/metrics"),
    { DB },
  );
  assert.equal(missing.status, 503);
  const unauthorized = await worker.fetch(new Request("https://worker.example/admin/metrics", {
    headers: { Authorization: "Bearer wrong-monitoring-secret" },
  }), {
    MONITORING_READ_SECRET: "monitoring-read-secret-that-is-at-least-32-characters",
    DB,
  });
  assert.equal(unauthorized.status, 401);
  const wrongMethod = await worker.fetch(new Request("https://worker.example/admin/metrics", {
    method: "POST",
  }), {});
  assert.equal(wrongMethod.status, 405);
  assert.equal(touched, false);
});

test("monitoring endpoint returns a generic unavailable response when aggregate queries fail", async () => {
  const secret = "monitoring-read-secret-that-is-at-least-32-characters";
  const response = await worker.fetch(new Request("https://worker.example/admin/metrics", {
    headers: { Authorization: `Bearer ${secret}` },
  }), { MONITORING_READ_SECRET: secret, DB: monitoringDb({ fail: true }) });
  assert.equal(response.status, 503);
  assert.deepEqual(await response.json(), { error: "monitoring_query_failed" });
});


function jobQueueDb(captured) {
  return {
    prepare(sql) {
      return {
        bind(...values) {
          return {
            first: async () => sql.includes("INSERT INTO telegram_processed_updates")
              ? { update_id: values[0] }
              : null,
            run: async () => {
              if (sql.includes("INSERT OR IGNORE INTO telegram_jobs")) captured.push(values);
              const changes = sql.includes("INSERT OR IGNORE INTO telegram_jobs")
                || sql.includes("UPDATE telegram_processed_updates SET state='sending'")
                || sql.includes("UPDATE telegram_processed_updates SET state='done'")
                ? 1
                : 0;
              return { success: true, meta: { changes } };
            },
          };
        },
      };
    },
  };
}

test("Telegram media updates are acknowledged without downloading, enqueueing, or forwarding file identifiers", async () => {
  const capturedJobs = [];
  const sentMessages = [];
  const previousFetch = globalThis.fetch;
  const mediaCases = [
    ["photo", [{ file_id: "private-file-id-photo" }]],
    ["video", { file_id: "private-file-id-video" }],
    ["document", { file_id: "private-file-id-document" }],
    ["audio", { file_id: "private-file-id-audio" }],
    ["voice", { file_id: "private-file-id-voice" }],
    ["animation", { file_id: "private-file-id-animation" }],
    ["video_note", { file_id: "private-file-id-video-note" }],
    ["sticker", { file_id: "private-file-id-sticker" }],
  ];

  globalThis.fetch = async (url, options) => {
    sentMessages.push({ url: String(url), body: JSON.parse(options.body) });
    return new Response(JSON.stringify({ ok: true, result: { message_id: 700 } }), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  };

  try {
    const env = { ...bridgeEnv, DB: jobQueueDb(capturedJobs) };
    for (const [index, [field, value]] of mediaCases.entries()) {
      const response = await worker.fetch(new Request("https://worker.example/telegram/webhook", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          "X-Telegram-Bot-Api-Secret-Token": bridgeEnv.TELEGRAM_WEBHOOK_SECRET,
        },
        body: JSON.stringify({
          update_id: 80000 + index,
          message: {
            from: { id: 123456789 },
            chat: { id: 123456789, type: "private" },
            [field]: value,
            caption: "/task analysis.summarize | do not dispatch media captions",
          },
        }),
      }), env);

      assert.equal(response.status, 200);
      assert.deepEqual(await response.json(), { ok: true });
    }

    assert.equal(capturedJobs.length, 0, "media must not enter the EL_AI bridge queue");
    assert.equal(sentMessages.length, mediaCases.length);
    for (const sent of sentMessages) {
      assert.match(sent.body.text, /پردازش.*هنوز فعال نیست/);
      assert.match(sent.body.text, /دانلود یا به EL_AI\/Hub منتقل نشد/);
    }
    const serializedOutput = JSON.stringify({ capturedJobs, sentMessages });
    for (const [, value] of mediaCases) {
      const fileIds = Array.isArray(value) ? value.map((item) => item.file_id) : [value.file_id];
      for (const fileId of fileIds) {
        assert.equal(serializedOutput.includes(fileId), false);
      }
    }
  } finally {
    globalThis.fetch = previousFetch;
  }
});

test("/task queues an encrypted policy-gated Hub request with a stable idempotency key", async () => {
  const captured = [];
  const env = { ...bridgeEnv, DB: jobQueueDb(captured) };
  const response = await worker.fetch(new Request("https://worker.example/telegram/webhook", {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "X-Telegram-Bot-Api-Secret-Token": bridgeEnv.TELEGRAM_WEBHOOK_SECRET,
    },
    body: JSON.stringify({
      update_id: 12345,
      message: {
        from: { id: 123456789 },
        chat: { id: 123456789, type: "private" },
        text: "/task analysis.summarize | Summarize the current project status",
      },
    }),
  }), env);

  assert.equal(response.status, 200);
  assert.equal(captured.length, 1);
  const [jobId, updateId, chatId, userId, encryptedPayload] = captured[0];
  assert.ok(jobId);
  assert.equal(updateId, 12345);
  assert.equal(chatId, 123456789);
  assert.equal(userId, 123456789);
  assert.equal(typeof encryptedPayload, "string");
  assert.equal(encryptedPayload.includes("Summarize the current project status"), false);

  const record = JSON.parse(encryptedPayload);
  const keyBytes = Uint8Array.from(atob(bridgeEnv.QUEUE_ENCRYPTION_KEY.replace(/-/g, "+").replace(/_/g, "/")), c => c.charCodeAt(0));
  const key = await crypto.subtle.importKey("raw", keyBytes, "AES-GCM", false, ["decrypt"]);
  const plaintext = await crypto.subtle.decrypt(
    { name: "AES-GCM", iv: new Uint8Array(record.iv) },
    key,
    new Uint8Array(record.ciphertext),
  );
  assert.deepEqual(JSON.parse(new TextDecoder().decode(plaintext)), {
    command: "dispatch",
    text: "/task analysis.summarize | Summarize the current project status",
  });
});

test("/task rejects malformed input without enqueueing a Hub job", async () => {
  const captured = [];
  let sentMessage = null;
  const previousFetch = globalThis.fetch;
  globalThis.fetch = async (_url, options) => {
    sentMessage = JSON.parse(options.body);
    return new Response(JSON.stringify({ ok: true, result: {} }), { status: 200 });
  };
  try {
    const response = await worker.fetch(new Request("https://worker.example/telegram/webhook", {
      method: "POST",
      headers: {
        "content-type": "application/json",
        "X-Telegram-Bot-Api-Secret-Token": bridgeEnv.TELEGRAM_WEBHOOK_SECRET,
      },
      body: JSON.stringify({
        update_id: 12346,
        message: {
          from: { id: 123456789 },
          chat: { id: 123456789, type: "private" },
          text: "/task invalid input without delimiter",
        },
      }),
    }), { ...bridgeEnv, DB: jobQueueDb(captured) });
    assert.equal(response.status, 200);
    assert.equal(captured.length, 0);
    assert.match(sentMessage.text, /فرمت صحیح/);
  } finally {
    globalThis.fetch = previousFetch;
  }
});


test("/taskresult queues a scoped, encrypted result lookup for a validated UUID", async () => {
  const captured = [];
  const response = await worker.fetch(new Request("https://worker.example/telegram/webhook", {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "X-Telegram-Bot-Api-Secret-Token": bridgeEnv.TELEGRAM_WEBHOOK_SECRET,
    },
    body: JSON.stringify({
      update_id: 22345,
      message: {
        from: { id: 123456789 },
        chat: { id: 123456789, type: "private" },
        text: "/taskresult c9d78b6a-18c8-4e76-a8b1-49f09a9ec1e2",
      },
    }),
  }), { ...bridgeEnv, DB: jobQueueDb(captured) });

  assert.equal(response.status, 200);
  assert.equal(captured.length, 1);
  const [, updateId, , , encryptedPayload] = captured[0];
  assert.equal(updateId, 22345);
  assert.equal(encryptedPayload.includes("c9d78b6a-18c8-4e76-a8b1-49f09a9ec1e2"), false);
  const record = JSON.parse(encryptedPayload);
  const keyBytes = Uint8Array.from(atob(bridgeEnv.QUEUE_ENCRYPTION_KEY), c => c.charCodeAt(0));
  const key = await crypto.subtle.importKey("raw", keyBytes, "AES-GCM", false, ["decrypt"]);
  const plaintext = await crypto.subtle.decrypt(
    { name: "AES-GCM", iv: new Uint8Array(record.iv) },
    key,
    new Uint8Array(record.ciphertext),
  );
  assert.deepEqual(JSON.parse(new TextDecoder().decode(plaintext)), {
    command: "dispatch",
    text: "/taskresult c9d78b6a-18c8-4e76-a8b1-49f09a9ec1e2",
  });
});

test("/taskresult rejects invalid UUIDs without enqueueing a job", async () => {
  const captured = [];
  let sentMessage = null;
  const previousFetch = globalThis.fetch;
  globalThis.fetch = async (_url, options) => {
    sentMessage = JSON.parse(options.body);
    return new Response(JSON.stringify({ ok: true, result: {} }), { status: 200 });
  };
  try {
    const response = await worker.fetch(new Request("https://worker.example/telegram/webhook", {
      method: "POST",
      headers: {
        "content-type": "application/json",
        "X-Telegram-Bot-Api-Secret-Token": bridgeEnv.TELEGRAM_WEBHOOK_SECRET,
      },
      body: JSON.stringify({
        update_id: 22346,
        message: {
          from: { id: 123456789 },
          chat: { id: 123456789, type: "private" },
          text: "/taskresult ../../private",
        },
      }),
    }), { ...bridgeEnv, DB: jobQueueDb(captured) });
    assert.equal(response.status, 200);
    assert.equal(captured.length, 0);
    assert.match(sentMessage.text, /فرمت صحیح/);
  } finally {
    globalThis.fetch = previousFetch;
  }
});

test("Telegram delivery classification quarantines ambiguous API outcomes", () => {
  assert.equal(classifyTelegramDeliveryResponse(true, { ok: true, result: { message_id: 1 } }), "delivered");
  assert.equal(classifyTelegramDeliveryResponse(true, { ok: true }), "ambiguous");
  assert.equal(classifyTelegramDeliveryResponse(true, { ok: true, result: null }), "delivered");
  assert.equal(classifyTelegramDeliveryResponse(false, { ok: false, error_code: 400 }), "rejected");
  assert.equal(classifyTelegramDeliveryResponse(false, null), "ambiguous");
  assert.equal(classifyTelegramDeliveryResponse(true, null), "ambiguous");
  assert.equal(classifyTelegramDeliveryResponse(true, { ok: false }), "rejected");
});

test("Telegram retry policy honors bounded exponential backoff and Telegram retry_after", () => {
  assert.equal(retryDelaySeconds(1), 1);
  assert.equal(retryDelaySeconds(3), 4);
  assert.equal(retryDelaySeconds(3, 9), 9);
  assert.equal(retryDelaySeconds(9, 9000), 3600);
});

test("bridge pull quarantines expired sending jobs and never reclaims them automatically", async () => {
  const statements = [];
  const db = {
    prepare(sql) {
      return {
        bind(...values) {
          return {
            first: async () => {
              statements.push({ sql, values, method: "first" });
              if (sql.includes("INSERT INTO bridge_nonces")) return { nonce_hash: "accepted" };
              return null;
            },
            run: async () => {
              statements.push({ sql, values, method: "run" });
              return { success: true };
            },
          };
        },
      };
    },
  };
  const body = "{}";
  const timestamp = String(Math.floor(Date.now() / 1000));
  const nonce = "test-nonce-value-with-more-than-20";
  const bodyHash = Array.from(new Uint8Array(await crypto.subtle.digest(
    "SHA-256",
    new TextEncoder().encode(body),
  )), (byte) => byte.toString(16).padStart(2, "0")).join("");
  const signed = [timestamp, nonce, "POST", "/bridge/pull", bodyHash].join("\n");
  const key = await crypto.subtle.importKey(
    "raw",
    new TextEncoder().encode(bridgeEnv.BRIDGE_SHARED_SECRET),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  const signatureBytes = new Uint8Array(await crypto.subtle.sign(
    "HMAC",
    key,
    new TextEncoder().encode(signed),
  ));
  const signature = Array.from(signatureBytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
  const response = await worker.fetch(new Request("https://worker.example/bridge/pull", {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "X-Bridge-Timestamp": timestamp,
      "X-Bridge-Nonce": nonce,
      "X-Bridge-Signature": signature,
    },
    body,
  }), { ...bridgeEnv, DB: db });

  assert.equal(response.status, 200);
  assert.deepEqual(await response.json(), { job: null });
  const quarantine = statements.find((item) => item.sql.includes("SET state='delivery_unknown'"));
  const claim = statements.find((item) => item.sql.includes("UPDATE telegram_jobs SET state='leased'"));
  assert.ok(quarantine, "expired sending jobs must be quarantined");
  assert.ok(claim, "pending or expired leased jobs may be claimed");
  assert.ok(claim.sql.includes("state='pending'"));
  assert.ok(claim.sql.includes("state='leased'"));
  assert.ok(claim.sql.includes("attempts < ?"));
  assert.ok(claim.sql.includes("expires_at > unixepoch()"));
  assert.doesNotMatch(claim.sql, /state='sending'/);
});

test("ambiguous direct webhook replies are quarantined and duplicate updates are acknowledged without resending", async () => {
  let state = null;
  const db = {
    prepare(sql) {
      return {
        bind(...values) {
          return {
            first: async () => {
              if (sql.includes("INSERT INTO telegram_processed_updates")) {
                if (state === null) {
                  state = "processing";
                  return { update_id: values[0] };
                }
                return null;
              }
              if (sql.includes("SELECT state FROM telegram_processed_updates")) return { state };
              return null;
            },
            run: async () => {
              if (sql.includes("SET state='sending'")) state = "sending";
              if (sql.includes("SET state='delivery_unknown'") && sql.includes("WHERE update_id=?")) state = "delivery_unknown";
              if (sql.includes("SET state='done'")) state = "done";
              if (sql.includes("SET state='retry'")) state = "retry";
              return { success: true };
            },
          };
        },
      };
    },
  };
  const previousFetch = globalThis.fetch;
  let sendAttempts = 0;
  globalThis.fetch = async () => {
    sendAttempts += 1;
    throw new TypeError("simulated transport timeout");
  };
  const request = () => new Request("https://worker.example/telegram/webhook", {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "X-Telegram-Bot-Api-Secret-Token": bridgeEnv.TELEGRAM_WEBHOOK_SECRET,
    },
    body: JSON.stringify({
      update_id: 7654321,
      message: {
        from: { id: 123456789 },
        chat: { id: 123456789, type: "private" },
        text: "/start",
      },
    }),
  });
  try {
    const env = { ...bridgeEnv, DB: db };
    const first = await worker.fetch(request(), env);
    assert.equal(first.status, 200);
    assert.deepEqual(await first.json(), { ok: true, delivery_unknown: true });
    assert.equal(state, "delivery_unknown");
    const duplicate = await worker.fetch(request(), env);
    assert.equal(duplicate.status, 200);
    assert.deepEqual(await duplicate.json(), { ok: true, delivery_unknown: true });
    assert.equal(sendAttempts, 1);
  } finally {
    globalThis.fetch = previousFetch;
  }
});


test("malformed Telegram success payload is quarantined instead of marked delivered", async () => {
  let state = null;
  const db = {
    prepare(sql) {
      return {
        bind(...values) {
          return {
            first: async () => {
              if (sql.includes("INSERT INTO telegram_processed_updates")) {
                if (state === null) {
                  state = "processing";
                  return { update_id: values[0] };
                }
                return null;
              }
              if (sql.includes("SELECT state FROM telegram_processed_updates")) return { state };
              return null;
            },
            run: async () => {
              if (state === "processing" && sql.includes("SET state='sending'")) state = "sending";
              if (state === "sending" && sql.includes("SET state='delivery_unknown'")) state = "delivery_unknown";
              if (sql.includes("SET state='done'")) state = "done";
              if (sql.includes("SET outcome=")) return { success: true };
              return { success: true };
            },
          };
        },
      };
    },
  };
  const previousFetch = globalThis.fetch;
  let sendAttempts = 0;
  globalThis.fetch = async () => {
    sendAttempts += 1;
    return new Response(JSON.stringify({ ok: true, result: {} }), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  };
  const request = () => new Request("https://worker.example/telegram/webhook", {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "X-Telegram-Bot-Api-Secret-Token": bridgeEnv.TELEGRAM_WEBHOOK_SECRET,
    },
    body: JSON.stringify({
      update_id: 7654324,
      message: {
        from: { id: 123456789 },
        chat: { id: 123456789, type: "private" },
        text: "/start",
      },
    }),
  });
  try {
    const env = { ...bridgeEnv, DB: db };
    const first = await worker.fetch(request(), env);
    assert.equal(first.status, 200);
    assert.deepEqual(await first.json(), { ok: true, delivery_unknown: true });
    assert.equal(state, "delivery_unknown");
    const duplicate = await worker.fetch(request(), env);
    assert.equal(duplicate.status, 200);
    assert.deepEqual(await duplicate.json(), { ok: true, delivery_unknown: true });
    assert.equal(sendAttempts, 1, "an unconfirmed Telegram result must never be replayed");
  } finally {
    globalThis.fetch = previousFetch;
  }
});
test("successful Telegram send followed by D1 finalization failure is never replayed", async () => {
  let state = null;
  let leaseExpired = false;
  const dbTrace = [];
  const db = {
    prepare(sql) {
      dbTrace.push(sql);
      return {
        bind(...values) {
          return {
            first: async () => {
              if (sql.includes("INSERT INTO telegram_processed_updates")) {
                if (state === null) {
                  state = "processing";
                  return { update_id: values[0] };
                }
                return null;
              }
              if (sql.includes("SELECT state FROM telegram_processed_updates")) return { state };
              return null;
            },
            run: async () => {
              if (state === "sending" && leaseExpired && sql.includes("SET state='delivery_unknown'") && sql.includes("WHERE state='sending'")) state = "delivery_unknown";
              if (sql.includes("SET state='sending'")) state = "sending";
              if (sql.includes("SET state='done'") && sql.includes("processed_at=unixepoch()")) {
                throw new Error("simulated D1 finalization failure");
              }
              if (state === "processing" && sql.includes("SET state='retry'") && sql.includes("state='processing'")) state = "retry";
              return { success: true };
            },
          };
        },
      };
    },
  };
  const previousFetch = globalThis.fetch;
  let sendAttempts = 0;
  globalThis.fetch = async () => {
    sendAttempts += 1;
    return new Response(JSON.stringify({ ok: true, result: { message_id: 99 } }), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  };
  const request = () => new Request("https://worker.example/telegram/webhook", {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "X-Telegram-Bot-Api-Secret-Token": bridgeEnv.TELEGRAM_WEBHOOK_SECRET,
    },
    body: JSON.stringify({
      update_id: 7654322,
      message: {
        from: { id: 123456789 },
        chat: { id: 123456789, type: "private" },
        text: "/start",
      },
    }),
  });
  try {
    const env = { ...bridgeEnv, DB: db };
    const first = await worker.fetch(request(), env);
    assert.equal(sendAttempts, 1, `the first webhook must reach Telegram exactly once; state=${state}; SQL=${dbTrace.join(" | ")}`);
    assert.equal(first.status, 503);
    assert.equal(state, "sending", "a confirmed send with failed D1 finalization must retain its sending lease");
    const duplicate = await worker.fetch(request(), env);
    assert.equal(duplicate.status, 503);
    assert.deepEqual(await duplicate.json(), { error: "update_in_progress" });
    assert.equal(state, "sending", "an active sending lease must not be quarantined early");
    assert.equal(sendAttempts, 1);

    leaseExpired = true;
    const expiredDuplicate = await worker.fetch(request(), env);
    assert.equal(expiredDuplicate.status, 200);
    assert.deepEqual(await expiredDuplicate.json(), { ok: true, delivery_unknown: true });
    assert.equal(state, "delivery_unknown");
    assert.equal(sendAttempts, 1);
  } finally {
    globalThis.fetch = previousFetch;
  }
});


test("explicit Telegram rejection releases a webhook update for a safe retry", async () => {
  let state = null;
  const db = {
    prepare(sql) {
      return {
        bind(...values) {
          return {
            first: async () => {
              if (sql.includes("INSERT INTO telegram_processed_updates")) {
                if (state === null || state === "retry") {
                  state = "processing";
                  return { update_id: values[0] };
                }
                return null;
              }
              if (sql.includes("SELECT state FROM telegram_processed_updates")) return { state };
              return null;
            },
            run: async () => {
              if (sql.includes("SET state='sending'")) state = "sending";
              if (state === "sending" && sql.includes("SET state='retry'") && sql.includes("AND state='sending'")) state = "retry";
              if (sql.includes("SET state='done'")) state = "done";
              return { success: true };
            },
          };
        },
      };
    },
  };
  const previousFetch = globalThis.fetch;
  const previousConsoleError = console.error;
  const loggedEvents = [];
  let sendAttempts = 0;
  console.error = (line) => loggedEvents.push(String(line));
  globalThis.fetch = async () => {
    sendAttempts += 1;
    const payload = sendAttempts === 1
      ? { ok: false, error_code: 429, description: "Too Many Requests", parameters: { retry_after: 7 } }
      : { ok: true, result: { message_id: 100 } };
    return new Response(JSON.stringify(payload), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  };
  const request = () => new Request("https://worker.example/telegram/webhook", {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "X-Telegram-Bot-Api-Secret-Token": bridgeEnv.TELEGRAM_WEBHOOK_SECRET,
    },
    body: JSON.stringify({
      update_id: 7654323,
      message: {
        from: { id: 123456789 },
        chat: { id: 123456789, type: "private" },
        text: "/start",
      },
    }),
  });
  try {
    const env = { ...bridgeEnv, DB: db };
    const rejected = await worker.fetch(request(), env);
    assert.equal(rejected.status, 503);
    assert.deepEqual(await rejected.json(), { error: "temporary_failure" });
    assert.equal(rejected.headers.get("retry-after"), "7");
    assert.equal(state, "retry");
    assert.equal(sendAttempts, 1);
    assert.equal(loggedEvents.length, 1);
    const retryEvent = JSON.parse(loggedEvents[0]);
    assert.deepEqual(retryEvent, {
      event: "telegram_update_retry_scheduled",
      attempt: 1,
      retry_after: 7,
      reason: "rate_limited",
    });
    assert.equal(loggedEvents[0].includes("7654323"), false);

    const retried = await worker.fetch(request(), env);
    assert.equal(retried.status, 200);
    assert.deepEqual(await retried.json(), { ok: true });
    assert.equal(state, "done");
    assert.equal(sendAttempts, 2);
  } finally {
    globalThis.fetch = previousFetch;
    console.error = previousConsoleError;
  }
});

test("webhook failure telemetry excludes Telegram update IDs", async () => {
  const loggedEvents = [];
  const previousConsoleError = console.error;
  console.error = (line) => loggedEvents.push(String(line));
  const updateId = 7654324;
  const request = new Request("https://worker.example/telegram/webhook", {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "X-Telegram-Bot-Api-Secret-Token": bridgeEnv.TELEGRAM_WEBHOOK_SECRET,
    },
    body: JSON.stringify({
      update_id: updateId,
      message: {
        from: { id: 123456789 },
        chat: { id: 123456789, type: "private" },
        text: "/start",
      },
    }),
  });

  try {
    const response = await worker.fetch(request, {
      ...bridgeEnv,
      DB: { prepare() { throw new Error("simulated D1 failure"); } },
    });
    assert.equal(response.status, 503);
    assert.equal(loggedEvents.length, 1);
    const failureEvent = JSON.parse(loggedEvents[0]);
    assert.deepEqual(failureEvent, {
      event: "telegram_update_failed",
      reason: "internal_error",
    });
    assert.equal(loggedEvents[0].includes(String(updateId)), false);
  } finally {
    console.error = previousConsoleError;
  }
});

test("end-to-end webhook → encrypted D1 queue → signed EL_AI pull → Telegram completion is idempotent", async () => {
  let updateState = null;
  let queuedJob = null;
  let queuedJobState = null;
  let queuedJobAttempts = 0;
  let leaseHash = null;
  let queueInsertCount = 0;
  let telegramSendCount = 0;
  const nonces = new Set();
  const attempts = new Map();
  const db = {
    prepare(sql) {
      return {
        bind(...values) {
          return {
            first: async () => {
              if (sql.includes("INSERT INTO telegram_processed_updates")) {
                if (updateState === null || updateState === "retry") {
                  updateState = "processing";
                  return { update_id: values[0] };
                }
                return null;
              }
              if (sql.includes("SELECT state FROM telegram_processed_updates")) {
                return updateState ? { state: updateState } : null;
              }
              if (sql.includes("INSERT INTO bridge_nonces")) {
                const nonceHash = values[0];
                if (nonces.has(nonceHash)) return null;
                nonces.add(nonceHash);
                return { nonce_hash: nonceHash };
              }
              if (sql.startsWith("UPDATE telegram_jobs SET state='leased'")) {
                if (queuedJobState !== "pending" || !queuedJob) return null;
                if (queuedJobAttempts >= 8 || queuedJob.expires_at <= Math.floor(Date.now() / 1000)) return null;
                queuedJobState = "leased";
                leaseHash = values[0];
                queuedJobAttempts += 1;
                return {
                  job_id: queuedJob.job_id,
                  update_id: queuedJob.update_id,
                  chat_id: queuedJob.chat_id,
                  telegram_user_id: queuedJob.telegram_user_id,
                  payload_ciphertext: queuedJob.payload_ciphertext,
                  attempts: queuedJobAttempts,
                };
              }
              if (sql.startsWith("UPDATE telegram_jobs SET state='sending'")) {
                if (queuedJobState !== "leased" || values[1] !== leaseHash) return null;
                queuedJobState = "sending";
                return { chat_id: queuedJob.chat_id, update_id: queuedJob.update_id, attempts: queuedJobAttempts };
              }
              return null;
            },
            run: async () => {
              if (sql.includes("INSERT OR IGNORE INTO telegram_jobs")) {
                queueInsertCount += 1;
                const [jobId, updateId, chatId, userId, ciphertext, ttl] = values;
                queuedJob = {
                  job_id: jobId, update_id: updateId, chat_id: chatId,
                  telegram_user_id: userId, payload_ciphertext: ciphertext,
                  expires_at: Math.floor(Date.now() / 1000) + ttl,
                };
                queuedJobState = "pending";
                return { success: true, meta: { changes: 1 } };
              }
              if (sql.includes("UPDATE telegram_processed_updates SET state='sending'")) {
                if (updateState === "processing") updateState = "sending";
              }
              if (sql.includes("UPDATE telegram_processed_updates SET state='done'")) updateState = "done";
              if (sql.includes("UPDATE telegram_jobs SET state='done'")) queuedJobState = "done";
              if (sql.includes("INSERT INTO telegram_delivery_attempts")) {
                attempts.set(values[0], { outcome: "started", channel: values[3] });
              }
              if (sql.includes("UPDATE telegram_delivery_attempts SET outcome=")) {
                const attempt = attempts.get(values[5]);
                if (attempt) attempt.outcome = values[0];
              }
              return { success: true, meta: { changes: 1 } };
            },
          };
        },
      };
    },
  };
  const previousFetch = globalThis.fetch;
  globalThis.fetch = async (url) => {
    assert.match(String(url), /^https:\/\/api\.telegram\.org\/bot/);
    telegramSendCount += 1;
    return new Response(JSON.stringify({ ok: true, result: { message_id: 987 } }), {
      status: 200, headers: { "content-type": "application/json" },
    });
  };
  const env = { ...bridgeEnv, DB: db };
  const updateRequest = () => new Request("https://worker.example/telegram/webhook", {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "X-Telegram-Bot-Api-Secret-Token": bridgeEnv.TELEGRAM_WEBHOOK_SECRET,
    },
    body: JSON.stringify({
      update_id: 887766,
      message: {
        from: { id: 123456789 }, chat: { id: 123456789, type: "private" },
        text: "/task analysis.summarize | Verify bridge integration end to end",
      },
    }),
  });
  const signBridgeRequest = async (path, body, nonce) => {
    const timestamp = String(Math.floor(Date.now() / 1000));
    const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(body)));
    const bodyHash = Array.from(digest, (byte) => byte.toString(16).padStart(2, "0")).join("");
    const signed = [timestamp, nonce, "POST", path, bodyHash].join("\n");
    const key = await crypto.subtle.importKey(
      "raw", new TextEncoder().encode(bridgeEnv.BRIDGE_SHARED_SECRET),
      { name: "HMAC", hash: "SHA-256" }, false, ["sign"],
    );
    const signatureBytes = new Uint8Array(await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(signed)));
    const signature = Array.from(signatureBytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
    return {
      method: "POST",
      headers: {
        "content-type": "application/json",
        "X-Bridge-Timestamp": timestamp,
        "X-Bridge-Nonce": nonce,
        "X-Bridge-Signature": signature,
      },
      body,
    };
  };
  try {
    const webhook = await worker.fetch(updateRequest(), env);
    assert.equal(webhook.status, 200);
    assert.deepEqual(await webhook.json(), { ok: true });
    assert.equal(queueInsertCount, 1);
    assert.equal(telegramSendCount, 0, "queued commands are not sent before EL_AI handles them");
    assert.ok(queuedJob?.payload_ciphertext);
    assert.equal(queuedJob.payload_ciphertext.includes("Verify bridge integration end to end"), false);

    const pullBody = "{}";
    const pullPath = "/bridge/pull";
    const pullSigned = await signBridgeRequest(pullPath, pullBody, "integration-pull-nonce-0000000001");
    const pullRequest = () => new Request("https://worker.example" + pullPath, pullSigned);
    const pulled = await worker.fetch(pullRequest(), env);
    assert.equal(pulled.status, 200);
    const result = await pulled.json();
    assert.ok(result.job);
    assert.equal(result.job.job_id, queuedJob.job_id);
    assert.equal(result.job.payload.command, "dispatch");
    assert.equal(result.job.payload.text, "/task analysis.summarize | Verify bridge integration end to end");
    assert.match(result.job.lease_token, /^[a-f0-9]{64}$/);
    assert.equal(result.job.attempts, 1);
    assert.equal(queuedJobState, "leased");

    const replay = await worker.fetch(pullRequest(), env);
    assert.equal(replay.status, 401, "HMAC nonce cannot be replayed");

    const completePath = "/bridge/complete";
    const acceptedReply = "😀".repeat(1950);
    assert.equal(new TextEncoder().encode(acceptedReply).length / 2, 3900);
    const completeBody = JSON.stringify({
      job_id: result.job.job_id, lease_token: result.job.lease_token, reply: acceptedReply,
    });
    const completeSigned = await signBridgeRequest(completePath, completeBody, "integration-complete-nonce-0001");
    const completed = await worker.fetch(new Request("https://worker.example" + completePath, completeSigned), env);
    assert.equal(completed.status, 200);
    assert.deepEqual(await completed.json(), { ok: true });
    assert.equal(queuedJobState, "done");
    assert.equal(telegramSendCount, 1);
    assert.equal([...attempts.values()].filter((attempt) => attempt.outcome === "delivered").length, 1);

    const oversizedReply = "😀".repeat(1951);
    assert.equal(new TextEncoder().encode(oversizedReply).length / 2, 3902);
    const oversizedBody = JSON.stringify({
      job_id: result.job.job_id, lease_token: result.job.lease_token, reply: oversizedReply,
    });
    const oversizedSigned = await signBridgeRequest(
      completePath, oversizedBody, "integration-complete-nonce-0002",
    );
    const oversized = await worker.fetch(
      new Request("https://worker.example" + completePath, oversizedSigned), env,
    );
    assert.equal(oversized.status, 400);
    assert.deepEqual(await oversized.json(), { error: "invalid_completion" });
    assert.equal(queuedJobState, "done", "an oversized completion must not alter the completed job");
    assert.equal(telegramSendCount, 1, "an invalid completion must not send a second Telegram reply");

    const duplicate = await worker.fetch(updateRequest(), env);
    assert.equal(duplicate.status, 200);
    assert.deepEqual(await duplicate.json(), { ok: true, duplicate: true });
    assert.equal(queueInsertCount, 1, "duplicate Telegram updates cannot create another task");
    assert.equal(telegramSendCount, 1, "duplicate updates cannot create another Telegram reply");
  } finally {
    globalThis.fetch = previousFetch;
  }
});

test("stale webhook lease cannot release a reclaimed update back to retry", async () => {
  let row = null;
  let leaseExpired = false;
  let queueInsertFails = true;
  let queueInsertCount = 0;
  let attemptsReadStarted;
  let releaseAttemptsRead;
  const firstAttemptsRead = new Promise((resolve) => {
    attemptsReadStarted = resolve;
  });
  const attemptsReadGate = new Promise((resolve) => {
    releaseAttemptsRead = resolve;
  });
  let firstAttemptsReadBlocked = false;

  const db = {
    prepare(sql) {
      return {
        bind(...values) {
          return {
            first: async () => {
              if (sql.includes("INSERT INTO telegram_processed_updates")) {
                if (row === null) {
                  row = {
                    updateId: values[0],
                    state: "processing",
                    leaseHash: values[2],
                    attempts: 1,
                  };
                  return { update_id: values[0] };
                }
                if (leaseExpired && row.state === "processing") {
                  row.leaseHash = values[2];
                  row.attempts += 1;
                  leaseExpired = false;
                  return { update_id: values[0] };
                }
                return null;
              }
              if (sql.includes("SELECT state FROM telegram_processed_updates")) {
                return row ? { state: row.state } : null;
              }
              if (sql.includes("SELECT attempts FROM telegram_processed_updates")) {
                if (!firstAttemptsReadBlocked) {
                  firstAttemptsReadBlocked = true;
                  attemptsReadStarted();
                  await attemptsReadGate;
                }
                return row
                  && values[0] === row.updateId
                  && values[1] === row.leaseHash
                  ? { attempts: row.attempts }
                  : null;
              }
              return null;
            },
            run: async () => {
              if (sql.includes("INSERT OR IGNORE INTO telegram_jobs")) {
                if (queueInsertFails) {
                  queueInsertFails = false;
                  throw new Error("simulated temporary queue write failure");
                }
                queueInsertCount += 1;
                return { success: true, meta: { changes: 1 } };
              }
              if (sql.includes("SET state='done'") && sql.includes("telegram_processed_updates")) {
                const ownsLease = row
                  && values[0] === row.updateId
                  && values[1] === row.leaseHash
                  && ["processing", "sending"].includes(row.state);
                if (!ownsLease) return { success: true, meta: { changes: 0 } };
                row.state = "done";
                row.leaseHash = null;
                return { success: true, meta: { changes: 1 } };
              }
              if (sql.includes("SET state='retry'") && sql.includes("telegram_processed_updates")) {
                const ownsLease = row
                  && values[1] === row.updateId
                  && values[2] === row.leaseHash
                  && row.state === "processing";
                if (!ownsLease) return { success: true, meta: { changes: 0 } };
                row.state = "retry";
                row.leaseHash = null;
                return { success: true, meta: { changes: 1 } };
              }
              return { success: true, meta: { changes: 0 } };
            },
          };
        },
      };
    },
  };

  const updateRequest = () => new Request("https://worker.example/telegram/webhook", {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "X-Telegram-Bot-Api-Secret-Token": bridgeEnv.TELEGRAM_WEBHOOK_SECRET,
    },
    body: JSON.stringify({
      update_id: 7654326,
      message: {
        from: { id: 123456789 },
        chat: { id: 123456789, type: "private" },
        text: "/task analysis.summarize | Check stale lease release fencing",
      },
    }),
  });

  try {
    const env = { ...bridgeEnv, DB: db };
    // The first queue write fails, so its worker enters the retry/release path.
    const staleRequest = worker.fetch(updateRequest(), env);
    await firstAttemptsRead;
    leaseExpired = true;

    // A second delivery reclaims the expired update and completes with a new token.
    const currentResponse = await worker.fetch(updateRequest(), env);
    assert.equal(currentResponse.status, 200);
    assert.deepEqual(await currentResponse.json(), { ok: true });
    assert.equal(queueInsertCount, 1);
    assert.equal(row.state, "done");

    // The stale worker resumes with the old token. Its release UPDATE must be a no-op.
    releaseAttemptsRead();
    const staleResponse = await staleRequest;
    assert.equal(staleResponse.status, 503);
    assert.deepEqual(await staleResponse.json(), { error: "temporary_failure" });
    assert.equal(row.state, "done");
    assert.equal(row.leaseHash, null);
    assert.equal(row.attempts, 2);
  } finally {
    releaseAttemptsRead();
  }
});

test("expired webhook update leases fence stale workers before Telegram delivery", async () => {
  let row = null;
  let leaseExpired = false;
  let transitionCalls = 0;
  let signalFirstTransition;
  let releaseFirstTransition;
  const firstTransitionStarted = new Promise((resolve) => {
    signalFirstTransition = resolve;
  });
  const firstTransitionGate = new Promise((resolve) => {
    releaseFirstTransition = resolve;
  });

  const db = {
    prepare(sql) {
      return {
        bind(...values) {
          return {
            first: async () => {
              if (sql.includes("INSERT INTO telegram_processed_updates")) {
                if (row === null) {
                  row = {
                    updateId: values[0],
                    state: "processing",
                    leaseHash: values[2],
                    attempts: 1,
                  };
                  return { update_id: values[0] };
                }
                if (leaseExpired && row.state === "processing") {
                  row.leaseHash = values[2];
                  row.attempts += 1;
                  leaseExpired = false;
                  return { update_id: values[0] };
                }
                return null;
              }
              if (sql.includes("SELECT state FROM telegram_processed_updates")) {
                return row ? { state: row.state } : null;
              }
              if (sql.includes("SELECT attempts FROM telegram_processed_updates")) {
                return row && values[0] === row.updateId && values[1] === row.leaseHash
                  ? { attempts: row.attempts }
                  : null;
              }
              return null;
            },
            run: async () => {
              if (sql.includes("SET state='sending'") && sql.includes("telegram_processed_updates")) {
                transitionCalls += 1;
                if (transitionCalls === 1) {
                  signalFirstTransition();
                  await firstTransitionGate;
                }
                const ownsLease = row
                  && values[0] === row.updateId
                  && values[1] === row.leaseHash
                  && row.state === "processing";
                if (!ownsLease) return { success: true, meta: { changes: 0 } };
                row.state = "sending";
                return { success: true, meta: { changes: 1 } };
              }
              if (sql.includes("SET state='done'") && sql.includes("telegram_processed_updates")) {
                const ownsLease = row
                  && values[0] === row.updateId
                  && values[1] === row.leaseHash
                  && ["processing", "sending"].includes(row.state);
                if (!ownsLease) return { success: true, meta: { changes: 0 } };
                row.state = "done";
                row.leaseHash = null;
                return { success: true, meta: { changes: 1 } };
              }
              if (sql.includes("INSERT INTO telegram_delivery_attempts")) {
                return { success: true, meta: { changes: 1 } };
              }
              if (sql.includes("SET outcome=")) {
                return { success: true, meta: { changes: 1 } };
              }
              return { success: true, meta: { changes: 0 } };
            },
          };
        },
      };
    },
  };

  const previousFetch = globalThis.fetch;
  let sendAttempts = 0;
  globalThis.fetch = async () => {
    sendAttempts += 1;
    return new Response(JSON.stringify({ ok: true, result: { message_id: 501 } }), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  };
  const request = () => new Request("https://worker.example/telegram/webhook", {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "X-Telegram-Bot-Api-Secret-Token": bridgeEnv.TELEGRAM_WEBHOOK_SECRET,
    },
    body: JSON.stringify({
      update_id: 7654325,
      message: {
        from: { id: 123456789 },
        chat: { id: 123456789, type: "private" },
        text: "/start",
      },
    }),
  });

  try {
    const env = { ...bridgeEnv, DB: db };
    const staleRequest = worker.fetch(request(), env);
    await firstTransitionStarted;
    leaseExpired = true;

    // A second delivery reclaims the expired lease while the first worker is paused.
    const currentResponse = await worker.fetch(request(), env);
    assert.equal(currentResponse.status, 200);
    assert.deepEqual(await currentResponse.json(), { ok: true });
    assert.equal(row.state, "done");

    releaseFirstTransition();
    const staleResponse = await staleRequest;
    assert.equal(staleResponse.status, 503);
    assert.deepEqual(await staleResponse.json(), { error: "update_lease_lost" });
    assert.equal(sendAttempts, 1, "only the current lease owner may send a Telegram reply");
  } finally {
    releaseFirstTransition();
    globalThis.fetch = previousFetch;
  }
});


test("delivery quarantine listing requires its dedicated secret before any D1 access", async () => {
  let dbCalls = 0;
  const response = await worker.fetch(
    new Request("https://worker.example/admin/delivery-unknown", {
      headers: { authorization: "Bearer wrong-secret" },
    }),
    {
      DELIVERY_REVIEW_SECRET: "this-is-a-long-dedicated-delivery-review-secret",
      DB: { prepare() { dbCalls += 1; throw new Error("D1 must not be accessed"); } },
    },
  );

  assert.equal(response.status, 401);
  assert.deepEqual(await response.json(), { error: "unauthorized" });
  assert.equal(dbCalls, 0);
});

test("delivery quarantine listing exposes bounded metadata only", async () => {
  const secret = "this-is-a-long-dedicated-delivery-review-secret";
  const db = {
    prepare(sql) {
      return {
        first: async () => ({ unknown_jobs: 1, unknown_updates: 1 }),
        bind(...values) {
          return {
            all: async () => {
              assert.deepEqual(values, [10]);
              if (sql.includes("FROM telegram_jobs WHERE state='delivery_unknown'")) {
                return { results: [{
                  resource_id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                  queue_attempts: 2,
                  last_error: "delivery_outcome_unknown",
                  detected_at: 100,
                  delivery_attempt_count: 2,
                  last_attempt_at: 99,
                }] };
              }
              if (sql.includes("FROM telegram_processed_updates WHERE state='delivery_unknown'")) {
                return { results: [{
                  resource_id: "7654321",
                  queue_attempts: 1,
                  last_error: null,
                  detected_at: 101,
                  delivery_attempt_count: 1,
                  last_attempt_at: 101,
                }] };
              }
              throw new Error("Unexpected delivery review query");
            },
            first: async () => ({ unknown_jobs: 1, unknown_updates: 1 }),
          };
        },
      };
    },
  };
  const response = await worker.fetch(
    new Request("https://worker.example/admin/delivery-unknown?limit=10", {
      headers: { authorization: `Bearer ${secret}` },
    }),
    { DELIVERY_REVIEW_SECRET: secret, DB: db },
  );
  assert.equal(response.status, 200);
  const result = await response.json();
  assert.equal(result.total_unknown, 2);
  assert.equal(result.automatic_replay, false);
  assert.deepEqual(result.items.map((item) => item.resource_type), ["job", "update"]);
  const serialized = JSON.stringify(result);
  for (const forbidden of ["chat_id", "telegram_user_id", "payload_ciphertext", "message_text", "credentials"]) {
    assert.equal(serialized.includes(forbidden), false, `listing must not expose ${forbidden}`);
  }
});

test("delivery quarantine resolutions use one atomic audit batch and never requeue", async () => {
  const secret = "this-is-a-long-dedicated-delivery-review-secret";
  const batches = [];
  const db = {
    prepare(sql) {
      return {
        bind(...values) {
          return { sql, values };
        },
      };
    },
    async batch(statements) {
      batches.push(statements);
      return [{ meta: { changes: 1 } }, { meta: { changes: 1 } }];
    },
  };
  const cases = [
    {
      resource_type: "job",
      resource_id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
      decision: "confirmed_delivered",
      expected_state: "done",
    },
    {
      resource_type: "update",
      resource_id: "7654321",
      decision: "confirmed_not_delivered",
      expected_state: "failed",
    },
  ];

  for (const item of cases) {
    const response = await worker.fetch(
      new Request("https://worker.example/admin/delivery-unknown/resolve", {
        method: "POST",
        headers: {
          authorization: `Bearer ${secret}`,
          "content-type": "application/json",
        },
        body: JSON.stringify({ resource_type: item.resource_type, resource_id: item.resource_id, decision: item.decision, reason_code: "telegram_chat_history_checked" }),
      }),
      { DELIVERY_REVIEW_SECRET: secret, DB: db },
    );
    assert.equal(response.status, 200);
    const result = await response.json();
    assert.equal(result.state, item.expected_state);
    assert.equal(result.automatic_replay, false);
    assert.equal(result.decision, item.decision);

    const batch = batches.at(-1);
    assert.equal(batch.length, 2, "state transition and audit insert must use one D1.batch");
    assert.match(batch[0].sql, /state='delivery_unknown'/);
    assert.match(batch[0].sql, /NOT EXISTS/);
    assert.match(batch[0].sql, /telegram_delivery_reviews/);
    assert.match(batch[1].sql, /INSERT INTO telegram_delivery_reviews/);
    assert.match(batch[1].sql, /NOT EXISTS/);
    assert.ok(!batch.some((statement) => /SET state='retry'|SET state='pending'/.test(statement.sql)));
    assert.ok(!batch.some((statement) => statement.values?.includes(secret)));
  }
});

test("delivery quarantine resolution rejects stale records and unreviewable input", async () => {
  const secret = "this-is-a-long-dedicated-delivery-review-secret";
  let calls = 0;
  let lastBatch = [];
  const db = {
    prepare(sql) {
      return { bind(...values) { return { sql, values }; } };
    },
    async batch(statements) {
      calls += 1;
      lastBatch = statements;
      return [{ meta: { changes: 0 } }, { meta: { changes: 0 } }];
    },
  };
  const headers = {
    authorization: `Bearer ${secret}`,
    "content-type": "application/json",
  };
  const wrongMethod = await worker.fetch(
    new Request("https://worker.example/admin/delivery-unknown/resolve", {
      method: "GET", headers,
    }),
    { DELIVERY_REVIEW_SECRET: secret, DB: db },
  );
  assert.equal(wrongMethod.status, 405);
  assert.equal(calls, 0, "wrong method must not access D1");
  const base = {
    resource_type: "job",
    resource_id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
    decision: "confirmed_not_delivered",
    reason_code: "telegram_chat_history_checked",
  };
  const stale = await worker.fetch(
    new Request("https://worker.example/admin/delivery-unknown/resolve", {
      method: "POST", headers, body: JSON.stringify(base),
    }),
    { DELIVERY_REVIEW_SECRET: secret, DB: db },
  );
  assert.equal(stale.status, 409);
  assert.equal(calls, 1);
  assert.match(lastBatch[1].sql, /NOT EXISTS/);

  const wrongListMethod = await worker.fetch(
    new Request("https://worker.example/admin/delivery-unknown", {
      method: "POST", headers, body: JSON.stringify(base),
    }),
    { DELIVERY_REVIEW_SECRET: secret, DB: db },
  );
  assert.equal(wrongListMethod.status, 405);
  assert.equal(calls, 1);

  const invalid = await worker.fetch(
    new Request("https://worker.example/admin/delivery-unknown/resolve", {
      method: "POST", headers, body: JSON.stringify({ ...base, replay: true }),
    }),
    { DELIVERY_REVIEW_SECRET: secret, DB: db },
  );
  assert.equal(invalid.status, 400);
  assert.equal(calls, 1);
});
