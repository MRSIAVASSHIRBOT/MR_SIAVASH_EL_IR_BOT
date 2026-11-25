const MAX_BODY_BYTES = 64 * 1024;
const TELEGRAM_TIMEOUT_MS = 8000;
const MAX_DELIVERY_ATTEMPTS = 8;
const JOB_TTL_SECONDS = 7 * 24 * 60 * 60;
const UPDATE_TTL_SECONDS = 7 * 24 * 60 * 60;
const DELIVERY_RETRY_MAX_SECONDS = 300;
const HUB_CLIENT_ID_DEFAULT = "3a1c9d72-6f84-4b35-9e21-7d0c8a6f4b52";
const TELEGRAM_WEBHOOK_PATH = "/telegram/webhook";
const CLIENT_ID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

function getTelegramWebhookUrl(env) {
  if (typeof env.TELEGRAM_WEBHOOK_URL !== "string") return null;
  const candidate = env.TELEGRAM_WEBHOOK_URL.trim();
  if (!candidate || candidate.length > 2048) return null;
  try {
    const url = new URL(candidate);
    if (url.protocol !== "https:" || !url.hostname || url.username || url.password) return null;
    if (url.pathname !== TELEGRAM_WEBHOOK_PATH || url.search || url.hash) return null;
    const host = url.hostname.toLowerCase();
    if (host === "localhost" || host.endsWith(".localhost") || host.endsWith(".local") || host === "0.0.0.0" || host === "127.0.0.1" || host === "::1") return null;
    return url.toString();
  } catch {
    return null;
  }
}
function json(data, status = 200, extraHeaders = {}) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": "no-store",
      "x-content-type-options": "nosniff",
      ...extraHeaders,
    },
  });
}

export function constantTimeEqual(left, right) {
  if (typeof left !== "string" || typeof right !== "string") return false;
  const a = new TextEncoder().encode(left);
  const b = new TextEncoder().encode(right);
  let difference = a.length ^ b.length;
  const length = Math.max(a.length, b.length);
  for (let i = 0; i < length; i += 1) {
    difference |= (a[i] || 0) ^ (b[i] || 0);
  }
  return difference === 0;
}

export function parseTelegramCommand(text) {
  if (typeof text !== "string") return { command: "", args: [] };
  const parts = text.trim().split(/\s+/);
  const first = parts.shift() || "";
  if (!first.startsWith("/")) return { command: "", args: [] };
  return { command: first.split("@", 1)[0].toLowerCase(), args: parts };
}

function base64UrlToBytes(value) {
  const normalized = value.replace(/-/g, "+").replace(/_/g, "/");
  const binary = atob(normalized + "=".repeat((4 - (normalized.length % 4)) % 4));
  return Uint8Array.from(binary, (character) => character.charCodeAt(0));
}

async function queueKey(env) {
  if (typeof env.QUEUE_ENCRYPTION_KEY !== "string") throw new Error("queue encryption is not configured");
  const raw = base64UrlToBytes(env.QUEUE_ENCRYPTION_KEY);
  if (raw.byteLength !== 32) throw new Error("queue encryption key must be 32 bytes");
  return crypto.subtle.importKey("raw", raw, "AES-GCM", false, ["encrypt", "decrypt"]);
}

async function encryptPayload(value, env) {
  const key = await queueKey(env);
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const plaintext = new TextEncoder().encode(JSON.stringify(value));
  const ciphertext = await crypto.subtle.encrypt({ name: "AES-GCM", iv }, key, plaintext);
  return JSON.stringify({ iv: Array.from(iv), ciphertext: Array.from(new Uint8Array(ciphertext)) });
}

async function decryptPayload(value, env) {
  const record = JSON.parse(value);
  if (!Array.isArray(record.iv) || record.iv.length !== 12 || !Array.isArray(record.ciphertext)) {
    throw new Error("queued payload is invalid");
  }
  const plaintext = await crypto.subtle.decrypt(
    { name: "AES-GCM", iv: new Uint8Array(record.iv) },
    await queueKey(env),
    new Uint8Array(record.ciphertext),
  );
  return JSON.parse(new TextDecoder().decode(plaintext));
}

async function sha256Hex(value) {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value));
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

async function readBoundedJson(request) {
  const declared = Number(request.headers.get("content-length") || 0);
  if (declared > MAX_BODY_BYTES || !request.body) return { ok: false, status: declared > MAX_BODY_BYTES ? 413 : 400 };
  const reader = request.body.getReader();
  const chunks = [];
  let size = 0;
  try {
    while (true) {
      const part = await reader.read();
      if (part.done) break;
      size += part.value.byteLength;
      if (size > MAX_BODY_BYTES) {
        await reader.cancel();
        return { ok: false, status: 413 };
      }
      chunks.push(part.value);
    }
  } finally {
    reader.releaseLock();
  }
  const bytes = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.byteLength;
  }
  try {
    const value = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes));
    return value && typeof value === "object" && !Array.isArray(value)
      ? { ok: true, value, bytes }
      : { ok: false, status: 400 };
  } catch {
    return { ok: false, status: 400 };
  }
}

class TelegramDeliveryError extends Error {
  constructor(outcome, details = {}) {
    super("Telegram delivery did not return a confirmed success");
    this.name = "TelegramDeliveryError";
    this.outcome = outcome;
    this.httpStatus = Number.isInteger(details.httpStatus) ? details.httpStatus : null;
    this.telegramErrorCode = Number.isInteger(details.telegramErrorCode) ? details.telegramErrorCode : null;
    this.retryAfterSeconds = Number.isInteger(details.retryAfterSeconds)
      ? Math.max(0, Math.min(details.retryAfterSeconds, 3600))
      : null;
    this.errorKind = typeof details.errorKind === "string" ? details.errorKind : "unknown";
  }
}

class WebhookLeaseLostError extends Error {
  constructor() {
    super("Telegram webhook update lease is no longer owned by this request");
    this.name = "WebhookLeaseLostError";
  }
}

export function retryDelaySeconds(attemptNumber, retryAfterSeconds = null) {
  const attempt = Number.isSafeInteger(attemptNumber) ? Math.max(1, attemptNumber) : 1;
  const exponential = Math.min(2 ** Math.min(attempt - 1, 8), DELIVERY_RETRY_MAX_SECONDS);
  const serverDelay = Number.isSafeInteger(retryAfterSeconds)
    ? Math.max(0, Math.min(retryAfterSeconds, 3600))
    : 0;
  return Math.max(exponential, serverDelay);
}

async function recordDeliveryAttempt(env, context = {}) {
  const attemptId = crypto.randomUUID();
  await env.DB.prepare(
    "INSERT INTO telegram_delivery_attempts (attempt_id, update_id, job_id, channel, outcome, started_at) VALUES (?, ?, ?, ?, 'started', unixepoch())",
  ).bind(
    attemptId,
    Number.isSafeInteger(context.updateId) ? context.updateId : null,
    typeof context.jobId === "string" ? context.jobId : null,
    context.channel === "bridge" ? "bridge" : "webhook",
  ).run();
  return attemptId;
}

async function finishDeliveryAttempt(env, attemptId, outcome, error = null) {
  await env.DB.prepare(
    "UPDATE telegram_delivery_attempts SET outcome=?, http_status=?, telegram_error_code=?, retry_after=?, error_kind=?, completed_at=unixepoch() WHERE attempt_id=? AND outcome='started'",
  ).bind(
    outcome,
    error?.httpStatus ?? null,
    error?.telegramErrorCode ?? null,
    error?.retryAfterSeconds ?? null,
    error?.errorKind ?? null,
    attemptId,
  ).run();
}

export function classifyTelegramDeliveryResponse(responseOk, data) {
  if (data && data.ok === false) return "rejected";
  if (
    !responseOk
    || !data
    || data.ok !== true
    || !Object.prototype.hasOwnProperty.call(data, "result")
  ) {
    return "ambiguous";
  }
  return "delivered";
}

async function telegramCall(env, method, payload) {
  let response;
  try {
    response = await fetch("https://api.telegram.org/bot" + env.TELEGRAM_BOT_TOKEN + "/" + method, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(payload),
      signal: AbortSignal.timeout(TELEGRAM_TIMEOUT_MS),
      redirect: "error",
    });
  } catch {
    throw new TelegramDeliveryError("ambiguous", { errorKind: "network_or_timeout" });
  }
  const data = await response.json().catch(() => null);
  const outcome = classifyTelegramDeliveryResponse(response.ok, data);
  if (outcome !== "delivered") {
    throw new TelegramDeliveryError(outcome, {
      httpStatus: response.status,
      telegramErrorCode: Number.isInteger(data?.error_code) ? data.error_code : null,
      retryAfterSeconds: Number.isInteger(data?.parameters?.retry_after) ? data.parameters.retry_after : null,
      errorKind: outcome === "rejected" ? "telegram_rejected" : "malformed_response",
    });
  }
  return data.result;
}

async function sendMessage(env, chatId, text, delivery = null) {
  const context = delivery && typeof delivery === "object"
    ? delivery
    : { updateId: Number.isSafeInteger(delivery) ? delivery : null, channel: "webhook" };
  if (context.channel === "webhook" && Number.isSafeInteger(context.updateId)) {
    if (typeof context.leaseToken !== "string" || context.leaseToken.length !== 64) {
      throw new WebhookLeaseLostError();
    }
    const leaseHash = await sha256Hex(context.leaseToken);
    const transition = await env.DB.prepare(
      "UPDATE telegram_processed_updates SET state='sending', lease_until=unixepoch()+30 WHERE update_id=? AND state='processing' AND lease_until >= unixepoch() AND lease_token_hash=?",
    ).bind(context.updateId, leaseHash).run();
    // D1 always returns meta.changes. Metadata-free test adapters remain compatible.
    if (transition?.meta && Number(transition.meta.changes) !== 1) {
      throw new WebhookLeaseLostError();
    }
  }
  const attemptId = await recordDeliveryAttempt(env, context);
  try {
    const telegramPayload = {
      chat_id: chatId,
      text: String(text).slice(0, 4000),
      disable_web_page_preview: true,
    };
    if (
      typeof context.businessConnectionId === "string"
      && context.businessConnectionId.length > 0
      && context.businessConnectionId.length <= 256
    ) {
      telegramPayload.business_connection_id = context.businessConnectionId;
    }
    const result = await telegramCall(env, "sendMessage", telegramPayload);
    if (
      !result
      || typeof result !== "object"
      || Array.isArray(result)
      || !Number.isSafeInteger(result.message_id)
      || result.message_id <= 0
    ) {
      throw new TelegramDeliveryError("ambiguous", { errorKind: "malformed_response" });
    }
    await finishDeliveryAttempt(env, attemptId, "delivered");
    return result;
  } catch (error) {
    const outcome = error instanceof TelegramDeliveryError ? error.outcome : "ambiguous";
    await finishDeliveryAttempt(env, attemptId, outcome, error);
    throw error;
  }
}
async function registerWebhook(env) {
  const webhookUrl = getTelegramWebhookUrl(env);
  if (!webhookUrl) throw new Error("Telegram webhook URL is missing or invalid");
  const registered = await telegramCall(env, "setWebhook", {
    url: webhookUrl,
    secret_token: env.TELEGRAM_WEBHOOK_SECRET,
    allowed_updates: ["message", "business_connection", "business_message"],
    drop_pending_updates: false,
  });
  if (registered !== true) throw new Error("Telegram did not confirm webhook registration");
  const info = await telegramCall(env, "getWebhookInfo", {});
  if (info?.url !== webhookUrl) throw new Error("Telegram webhook read-back did not match");
  return info;
}

function validateTelegramEnvironment(env) {
  if (!env.TELEGRAM_BOT_TOKEN || !env.TELEGRAM_WEBHOOK_SECRET) {
    return "Telegram bot credentials are missing";
  }
  if (!env.DB || typeof env.DB.prepare !== "function") return "D1 database binding is missing";
  if (!getTelegramWebhookUrl(env)) return "Telegram webhook URL is missing or invalid";
  if (!/^\d{1,20}$/.test(String(env.ALLOWED_TELEGRAM_USER_ID || ""))) return "Owner Telegram ID is invalid";
  if (!/^[A-Za-z0-9_-]{32,128}$/.test(String(env.TELEGRAM_WEBHOOK_SECRET))) return "Telegram webhook secret format is invalid";
  return null;
}

function validateBridgeEnvironment(env) {
  if (!env.BRIDGE_SHARED_SECRET || String(env.BRIDGE_SHARED_SECRET).length < 32) {
    return "Bridge shared secret is missing or too short";
  }
  if (!/^[A-Za-z0-9_-]{43}$/.test(String(env.QUEUE_ENCRYPTION_KEY || ""))) {
    return "Queue encryption key format is invalid";
  }
  try {
    if (base64UrlToBytes(env.QUEUE_ENCRYPTION_KEY).byteLength !== 32) {
      return "Queue encryption key must encode exactly 32 bytes";
    }
  } catch {
    return "Queue encryption key format is invalid";
  }
  return null;
}

async function claimUpdate(env, updateId) {
  const leaseToken = Array.from(
    crypto.getRandomValues(new Uint8Array(32)),
    (byte) => byte.toString(16).padStart(2, "0"),
  ).join("");
  const leaseHash = await sha256Hex(leaseToken);
  await env.DB.prepare(
    "UPDATE telegram_processed_updates SET state='delivery_unknown', lease_until=0, lease_token_hash=NULL WHERE state='sending' AND lease_until < unixepoch()",
  ).bind().run();
  await env.DB.prepare(
    "UPDATE telegram_processed_updates SET state='expired', lease_until=0, lease_token_hash=NULL, processed_at=unixepoch() WHERE state IN ('processing','retry') AND expires_at > 0 AND expires_at <= unixepoch() AND lease_until < unixepoch()",
  ).bind().run();
  await env.DB.prepare(
    "UPDATE telegram_processed_updates SET state='failed', lease_until=0, lease_token_hash=NULL, processed_at=unixepoch() WHERE state IN ('processing','retry') AND attempts >= ? AND expires_at > unixepoch() AND lease_until < unixepoch()",
  ).bind(MAX_DELIVERY_ATTEMPTS).run();
  const result = await env.DB.prepare(
    "INSERT INTO telegram_processed_updates (update_id, state, lease_until, processed_at, attempts, expires_at, lease_token_hash) VALUES (?, 'processing', unixepoch()+15, NULL, 1, unixepoch()+?, ?) ON CONFLICT(update_id) DO UPDATE SET state='processing', lease_until=unixepoch()+15, lease_token_hash=excluded.lease_token_hash, attempts=telegram_processed_updates.attempts+1 WHERE telegram_processed_updates.state IN ('processing','retry') AND telegram_processed_updates.lease_until < unixepoch() AND telegram_processed_updates.expires_at > unixepoch() AND telegram_processed_updates.attempts < ? RETURNING update_id",
  ).bind(updateId, UPDATE_TTL_SECONDS, leaseHash, MAX_DELIVERY_ATTEMPTS).first();
  if (result) return { state: "claimed", leaseToken };
  const existing = await env.DB.prepare(
    "SELECT state FROM telegram_processed_updates WHERE update_id = ?",
  ).bind(updateId).first();
  if (existing?.state === "done") return "done";
  if (existing?.state === "delivery_unknown") return "unknown";
  if (existing?.state === "failed") return "failed";
  if (existing?.state === "expired") return "expired";
  return "busy";
}

async function completeUpdate(env, updateId, leaseToken) {
  const leaseHash = await sha256Hex(leaseToken);
  const result = await env.DB.prepare(
    "UPDATE telegram_processed_updates SET state='done', lease_until=0, lease_token_hash=NULL, processed_at=unixepoch() WHERE update_id=? AND lease_token_hash=? AND state IN ('processing','sending') AND lease_until >= unixepoch()",
  ).bind(updateId, leaseHash).run();
  return !result?.meta || Number(result.meta.changes) === 1;
}

async function releaseUpdate(env, updateId, leaseToken, attempts = 1) {
  // A failure before the send can be retried; a started send is never released.
  const leaseHash = await sha256Hex(leaseToken);
  if (attempts >= MAX_DELIVERY_ATTEMPTS) {
    await env.DB.prepare(
      "UPDATE telegram_processed_updates SET state='failed', lease_until=0, lease_token_hash=NULL, processed_at=unixepoch() WHERE update_id=? AND state='processing' AND lease_until >= unixepoch() AND lease_token_hash=?",
    ).bind(updateId, leaseHash).run();
    return;
  }
  const delay = retryDelaySeconds(attempts);
  await env.DB.prepare(
    "UPDATE telegram_processed_updates SET state='retry', lease_until=unixepoch()+?, lease_token_hash=NULL WHERE update_id=? AND state='processing' AND lease_until >= unixepoch() AND lease_token_hash=?",
  ).bind(delay, updateId, leaseHash).run();
}

async function enqueueJob(env, updateId, chatId, userId, payload) {
  const encrypted = await encryptPayload(payload, env);
  const jobId = crypto.randomUUID();
  const inserted = await env.DB.prepare(
    "INSERT OR IGNORE INTO telegram_jobs (job_id, update_id, chat_id, telegram_user_id, payload_ciphertext, state, lease_until, lease_token_hash, attempts, created_at, updated_at, available_at, expires_at, last_error) SELECT ?, ?, ?, ?, ?, 'pending', 0, NULL, 0, unixepoch(), unixepoch(), unixepoch(), unixepoch()+?, NULL WHERE (SELECT COUNT(*) FROM telegram_jobs WHERE state IN ('pending','leased','sending','delivery_unknown')) < 1000",
  ).bind(jobId, updateId, chatId, userId, encrypted, JOB_TTL_SECONDS).run();
  if (Number(inserted.meta?.changes || 0) > 0) return true;
  const existing = await env.DB.prepare("SELECT job_id FROM telegram_jobs WHERE update_id = ?").bind(updateId).first();
  return Boolean(existing);
}

const BRIDGE_OWNER_COMMANDS = new Set([
  "/hub", "/tasks", "/memory", "/memoryentry", "/memoryapprove",
  "/memorydream", "/memorycheck", "/task", "/taskstatus", "/taskprogress",
  "/taskplan", "/agentplan", "/taskplanrun", "/taskplans", "/taskplanstatus",
  "/taskplancancel", "/taskplanpause", "/taskplanresume", "/taskresult",
  "/taskcancel", "/taskhistory", "/videoproviders", "/videoroute",
  "/videohistory", "/videostatus", "/videocancel", "/videodrafts",
  "/videorenders", "/videorendercheck", "/videorender",
  "/videorenderstatus", "/videorendercancel", "/videoscenes",
  "/videoscenestatus", "/videoscenecancel", "/videoscenehistory",
  "/videosceneexport",
]);

function validBridgeDispatchText(text) {
  if (typeof text !== "string" || !text || text.length > 4096 || text !== text.trim()) return false;
  if (/[\u0000-\u001f\u007f]/.test(text)) return false;
  const tokens = text.split(/\s+/);
  const command = tokens[0].split("@", 1)[0].toLowerCase();
  if (!BRIDGE_OWNER_COMMANDS.has(command)) return false;
  // Preserve the legacy Worker-side validation for the two high-impact task inputs.
  if (command === "/task") {
    const input = text.slice(tokens[0].length).trim();
    const separator = input.indexOf("|");
    if (separator < 1) return false;
    const taskType = input.slice(0, separator).trim();
    const description = input.slice(separator + 1).trim();
    if (!/^[A-Za-z0-9_.-]{1,80}$/.test(taskType) || !description || description.length > 500) return false;
  }
  if (command === "/taskresult") {
    if (tokens.length !== 2 || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(tokens[1])) return false;
  }
  return true;
}

const TELEGRAM_MEDIA_FIELDS = Object.freeze([
  "photo",
  "video",
  "animation",
  "document",
  "audio",
  "voice",
  "video_note",
  "sticker",
]);

/**
 * Detect Telegram media without reading file identifiers, captions, or payload metadata.
 * Media is deliberately not downloaded or forwarded until a bounded storage contract exists.
 */
function hasTelegramMedia(message) {
  return TELEGRAM_MEDIA_FIELDS.some((field) => (
    Object.prototype.hasOwnProperty.call(message, field)
    && message[field] !== null
    && message[field] !== undefined
  ));
}

async function handleTelegramMessage(env, update, leaseToken) {
  const message = update.message;
  if (!message || typeof message !== "object") return;
  const userId = Number(message.from?.id);
  const chatId = Number(message.chat?.id);
  if (message.chat?.type !== "private" || userId !== Number(env.ALLOWED_TELEGRAM_USER_ID) || !Number.isSafeInteger(chatId)) return;

  if (hasTelegramMedia(message)) {
    await sendMessage(
      env,
      chatId,
      "پیام رسانه‌ای دریافت شد، اما پردازش تصویر، ویدئو و فایل هنوز فعال نیست. برای حفظ امنیت، فایل یا شناسهٔ آن دانلود یا به EL_AI/Hub منتقل نشد. لطفاً فعلاً پیام متنی ارسال کن.",
      { updateId: update.update_id, leaseToken, channel: "webhook" },
    );
    return;
  }

  const text = typeof message.text === "string" ? message.text.trim() : "";
  const { command, args } = parseTelegramCommand(text);
  if (command === "/start") {
    await sendMessage(env, chatId, "سلام ✨ ربات MR_SIAVASH_EL_IR_BOT آماده است. برای اطلاعات اتصال /pairinfo و راهنما /help را بفرست.", { updateId: update.update_id, leaseToken, channel: "webhook" });
    return;
  }
  if (command === "/help") {
    await sendMessage(env, chatId, "فرمان‌ها:\n/start — شروع\n/help — راهنما\n/id — شناسه تلگرام\n/pairinfo — شناسه اتصال\n/pair CODE — اتصال امن به Hub\n/hub — وضعیت Hub\n/tasks — فهرست وظایف\n/task TYPE | DESCRIPTION — ثبت وظیفه از مسیر سیاست Hub\n/taskresult UUID — نتیجه وظیفه\nسایر فرمان‌های فعال EL_AI از طریق Bridge امن پردازش می‌شوند.", { updateId: update.update_id, leaseToken, channel: "webhook" });
    return;
  }
  if (command === "/id") {
    await sendMessage(env, chatId, "شناسهٔ عددی تلگرام شما: " + userId, { updateId: update.update_id, leaseToken, channel: "webhook" });
    return;
  }
  if (command === "/pairinfo") {
    const clientId = String(env.HUB_CLIENT_ID || HUB_CLIENT_ID_DEFAULT);
    if (!CLIENT_ID_PATTERN.test(clientId)) {
      await sendMessage(env, chatId, "شناسهٔ کلاینت در Worker معتبر نیست؛ تنظیمات سرویس را بررسی کن.", { updateId: update.update_id, leaseToken, channel: "webhook" });
      return;
    }
    await sendMessage(env, chatId, "شناسه تلگرام: " + userId + "\nشناسه کلاینت HUB: " + clientId + "\nسطح دسترسی پیشنهادی: status:read", { updateId: update.update_id, leaseToken, channel: "webhook" });
    return;
  }
  if (command === "/pair") {
    if (validateBridgeEnvironment(env)) {
      await sendMessage(env, chatId, "اتصال HUB هنوز پیکربندی نشده است.", { updateId: update.update_id, leaseToken, channel: "webhook" });
      return;
    }
    if (args.length !== 1 || args[0].length < 32 || args[0].length > 128 || /\s/.test(args[0])) {
      await sendMessage(env, chatId, "فرمت صحیح: /pair کد_یک‌بارمصرف", { updateId: update.update_id, leaseToken, channel: "webhook" });
      return;
    }
    const queued = await enqueueJob(env, update.update_id, chatId, userId, { command: "pair", pairing_code: args[0] });
    if (!queued) await sendMessage(env, chatId, "صف درخواست‌ها موقتاً پر است؛ کمی بعد دوباره تلاش کن.", { updateId: update.update_id, leaseToken, channel: "webhook" });
    return;
  }
  if (command === "/status" || command === "/hub" || command === "/tasks") {
    if (validateBridgeEnvironment(env)) {
      await sendMessage(env, chatId, "اتصال HUB هنوز پیکربندی نشده است.", { updateId: update.update_id, leaseToken, channel: "webhook" });
      return;
    }
    const normalized = command === "/tasks" ? "tasks" : "status";
    const queued = await enqueueJob(env, update.update_id, chatId, userId, { command: normalized });
    if (!queued) await sendMessage(env, chatId, "صف درخواست‌ها موقتاً پر است؛ کمی بعد دوباره تلاش کن.", { updateId: update.update_id, leaseToken, channel: "webhook" });
    return;
  }
  if (BRIDGE_OWNER_COMMANDS.has(command)) {
    if (validateBridgeEnvironment(env)) {
      await sendMessage(env, chatId, "اتصال EL_AI و HUB هنوز پیکربندی نشده است.", { updateId: update.update_id, leaseToken, channel: "webhook" });
      return;
    }
    if (!validBridgeDispatchText(text)) {
      const validationMessage = command === "/task"
        ? "فرمت صحیح: /task نوع.کار | شرح کار (حداکثر ۵۰۰ نویسه)"
        : command === "/taskresult"
          ? "فرمت صحیح: /taskresult شناسه کامل UUID"
          : "ساختار فرمان معتبر نیست یا فرمان در Bridge مجاز نیست.";
      await sendMessage(env, chatId, validationMessage, { updateId: update.update_id, leaseToken, channel: "webhook" });
      return;
    }
    const queued = await enqueueJob(env, update.update_id, chatId, userId, { command: "dispatch", text });
    if (!queued) await sendMessage(env, chatId, "صف درخواست‌ها موقتاً پر است؛ کمی بعد دوباره تلاش کن.", { updateId: update.update_id, leaseToken, channel: "webhook" });
    return;
  }
  await sendMessage(env, chatId, "این فرمان در Bridge فعال نیست. برای راهنما /help را بفرست.", { updateId: update.update_id, leaseToken, channel: "webhook" });
}

function businessAllowedChatIds(env) {
  const raw = String(env.BUSINESS_ALLOWED_CHAT_IDS || "").trim();
  if (!raw) return new Set();
  const entries = raw.split(",").map((item) => item.trim()).filter(Boolean);
  if (entries.length > 100 || entries.some((item) => !/^\d{1,16}$/.test(item) || !Number.isSafeInteger(Number(item)) || Number(item) <= 0)) {
    return new Set();
  }
  return new Set(entries.map(Number));
}

async function recordBusinessConnection(env, update) {
  const connection = update?.business_connection;
  const ownerId = Number(connection?.user?.id);
  const connectionId = typeof connection?.id === "string" ? connection.id : "";
  if (
    !connection
    || !connectionId
    || connectionId.length > 256
    || ownerId !== Number(env.ALLOWED_TELEGRAM_USER_ID)
    || !Number.isSafeInteger(ownerId)
  ) return false;

  const connectionHash = await sha256Hex(connectionId);
  const isEnabled = connection.is_enabled === true ? 1 : 0;
  const canReadMessages = connection.rights?.can_read_messages === true ? 1 : 0;
  const canReply = connection.rights?.can_reply === true ? 1 : 0;
  await env.DB.prepare(
    "INSERT INTO telegram_business_connections (connection_id_hash, owner_user_id, is_enabled, can_read_messages, can_reply, updated_at) VALUES (?, ?, ?, ?, ?, unixepoch()) ON CONFLICT(connection_id_hash) DO UPDATE SET owner_user_id=excluded.owner_user_id, is_enabled=excluded.is_enabled, can_read_messages=excluded.can_read_messages, can_reply=excluded.can_reply, updated_at=unixepoch()",
  ).bind(connectionHash, ownerId, isEnabled, canReadMessages, canReply).run();
  return true;
}

async function handleTelegramBusinessMessage(env, update, leaseToken) {
  const message = update?.business_message;
  if (!message || typeof message !== "object") return;
  const ownerId = Number(env.ALLOWED_TELEGRAM_USER_ID);
  const chatId = Number(message.chat?.id);
  const senderId = Number(message.from?.id);
  const connectionId = typeof message.business_connection_id === "string"
    ? message.business_connection_id
    : "";
  if (
    message.chat?.type !== "private"
    || !Number.isSafeInteger(chatId)
    || chatId <= 0
    || !Number.isSafeInteger(senderId)
    || senderId <= 0
    || chatId !== senderId
    || senderId === ownerId
    || message.from?.is_bot === true
    || !connectionId
    || connectionId.length > 256
    || !businessAllowedChatIds(env).has(chatId)
  ) return;

  const connectionHash = await sha256Hex(connectionId);
  const connection = await env.DB.prepare(
    "SELECT is_enabled, can_read_messages, can_reply FROM telegram_business_connections WHERE connection_id_hash=? AND owner_user_id=?",
  ).bind(connectionHash, ownerId).first();
  if (
    Number(connection?.is_enabled) !== 1
    || Number(connection?.can_read_messages) !== 1
    || Number(connection?.can_reply) !== 1
  ) return;

  // Business automation is text-only and command-scoped in this phase.
  // Media, free-form conversation and unrecognized commands are not processed.
  if (hasTelegramMedia(message) || typeof message.text !== "string") return;
  const { command } = parseTelegramCommand(message.text.trim());
  let reply = "";
  if (command === "/start") {
    reply = "اتصال Business فعال است. برای مشاهدهٔ امکانات مجاز /help را بفرست.";
  } else if (command === "/help") {
    reply = "فرمان‌های فعلی: /start، /help و /status. پردازش هوشمند پیام‌های مخاطبان هنوز فعال نشده است.";
  } else if (command === "/status") {
    reply = "اتصال Business فعال و مجاز است.";
  } else {
    return;
  }

  await sendMessage(env, chatId, reply, {
    updateId: update.update_id,
    leaseToken,
    channel: "webhook",
    businessConnectionId: connectionId,
  });
}

async function handleTelegramUpdate(env, update, leaseToken) {
  if (update?.business_connection) {
    await recordBusinessConnection(env, update);
    return;
  }
  if (update?.business_message) {
    await handleTelegramBusinessMessage(env, update, leaseToken);
    return;
  }
  if (update?.message) {
    await handleTelegramMessage(env, update, leaseToken);
  }
}

async function bridgeSignatureValid(request, bodyBytes, env) {
  const timestamp = request.headers.get("X-Bridge-Timestamp") || "";
  const nonce = request.headers.get("X-Bridge-Nonce") || "";
  const supplied = request.headers.get("X-Bridge-Signature") || "";
  if (!/^\d{10}$/.test(timestamp) || !/^[A-Za-z0-9_-]{20,80}$/.test(nonce) || !/^[a-f0-9]{64}$/i.test(supplied)) {
    return false;
  }
  if (Math.abs(Math.floor(Date.now() / 1000) - Number(timestamp)) > 60) return false;
  const bodyHash = await sha256Hex(new TextDecoder().decode(bodyBytes));
  const message = [timestamp, nonce, request.method, new URL(request.url).pathname, bodyHash].join("\n");
  const key = await crypto.subtle.importKey(
    "raw",
    new TextEncoder().encode(env.BRIDGE_SHARED_SECRET),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["verify"],
  );
  const signatureBytes = Uint8Array.from(supplied.match(/.{2}/g), (part) => parseInt(part, 16));
  const valid = await crypto.subtle.verify("HMAC", key, signatureBytes, new TextEncoder().encode(message));
  if (!valid) return false;
  const nonceHash = await sha256Hex(nonce);
  const inserted = await env.DB.prepare(
    "INSERT INTO bridge_nonces (nonce_hash, expires_at) VALUES (?, unixepoch()+120) ON CONFLICT(nonce_hash) DO NOTHING RETURNING nonce_hash",
  ).bind(nonceHash).first();
  return Boolean(inserted);
}

async function bridgePull(env) {
  const leaseToken = Array.from(crypto.getRandomValues(new Uint8Array(32)), (byte) => byte.toString(16).padStart(2, "0")).join("");
  const leaseHash = await sha256Hex(leaseToken);
  // Never replay a job whose Telegram send started and then lost its final acknowledgement.
  await env.DB.prepare(
    "UPDATE telegram_jobs SET state='delivery_unknown', lease_until=0, lease_token_hash=NULL, last_error='expired_sending_lease', updated_at=unixepoch() WHERE state='sending' AND lease_until < unixepoch()",
  ).bind().run();
  await env.DB.prepare(
    "UPDATE telegram_jobs SET state='expired', lease_until=0, lease_token_hash=NULL, last_error='job_ttl_elapsed', updated_at=unixepoch() WHERE state IN ('pending','leased') AND expires_at <= unixepoch() AND lease_until < unixepoch()",
  ).bind().run();
  await env.DB.prepare(
    "UPDATE telegram_jobs SET state='failed', lease_until=0, lease_token_hash=NULL, last_error='retry_limit_reached', updated_at=unixepoch() WHERE state IN ('pending','leased') AND attempts >= ? AND available_at <= unixepoch() AND lease_until < unixepoch()",
  ).bind(MAX_DELIVERY_ATTEMPTS).run();
  const job = await env.DB.prepare(
    "UPDATE telegram_jobs SET state='leased', lease_until=unixepoch()+60, lease_token_hash=?, attempts=attempts+1, updated_at=unixepoch() WHERE job_id=(SELECT job_id FROM telegram_jobs WHERE expires_at > unixepoch() AND attempts < ? AND available_at <= unixepoch() AND ((state='pending' AND lease_until <= unixepoch()) OR (state='leased' AND lease_until < unixepoch())) ORDER BY created_at LIMIT 1) RETURNING job_id, update_id, chat_id, telegram_user_id, payload_ciphertext, attempts",
  ).bind(leaseHash, MAX_DELIVERY_ATTEMPTS).first();
  if (!job) return { job: null };
  try {
    const payload = await decryptPayload(job.payload_ciphertext, env);
    return {
      job: {
        job_id: job.job_id,
        update_id: Number(job.update_id),
        chat_id: Number(job.chat_id),
        telegram_user_id: Number(job.telegram_user_id),
        payload,
        attempts: Number(job.attempts),
        lease_token: leaseToken,
      },
    };
  } catch {
    await env.DB.prepare(
      "UPDATE telegram_jobs SET state='failed', lease_until=0, lease_token_hash=NULL, last_error='payload_decryption_failed', updated_at=unixepoch() WHERE job_id=? AND state='leased' AND lease_token_hash=?",
    ).bind(job.job_id, leaseHash).run();
    throw new Error("queued payload could not be decrypted");
  }
}

async function bridgeComplete(env, payload) {
  const jobId = typeof payload.job_id === "string" ? payload.job_id : "";
  const leaseToken = typeof payload.lease_token === "string" ? payload.lease_token : "";
  const reply = typeof payload.reply === "string" ? payload.reply : "";
  if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(jobId) || leaseToken.length !== 64 || !/^[a-f0-9]{64}$/i.test(leaseToken) || !reply.trim() || reply.length > 3900) {
    return json({ error: "invalid_completion" }, 400);
  }
  const leaseHash = await sha256Hex(leaseToken);
  const claimed = await env.DB.prepare(
    "UPDATE telegram_jobs SET state='sending', lease_until=unixepoch()+30, updated_at=unixepoch() WHERE job_id=? AND state='leased' AND lease_token_hash=? AND lease_until >= unixepoch() RETURNING chat_id, update_id, attempts",
  ).bind(jobId, leaseHash).first();
  if (!claimed) return json({ error: "lease_not_valid" }, 409);
  try {
    await sendMessage(env, Number(claimed.chat_id), reply, {
      updateId: Number(claimed.update_id),
      jobId,
      channel: "bridge",
    });
  } catch (error) {
    const outcome = error instanceof TelegramDeliveryError ? error.outcome : "ambiguous";
    const attempts = Number(claimed.attempts || 1);
    const retryableRejection = outcome === "rejected" && (
      error.telegramErrorCode === 429
      || (error.httpStatus !== null && error.httpStatus >= 500)
      || (error.telegramErrorCode !== null && error.telegramErrorCode >= 500)
    );
    if (retryableRejection && attempts < MAX_DELIVERY_ATTEMPTS) {
      const delay = retryDelaySeconds(attempts, error.retryAfterSeconds);
      const rateLimited = error.telegramErrorCode === 429;
      await env.DB.prepare(
        "UPDATE telegram_jobs SET state='pending', available_at=unixepoch()+?, lease_until=0, lease_token_hash=NULL, last_error=?, updated_at=unixepoch() WHERE job_id=? AND state='sending' AND lease_token_hash=?",
      ).bind(delay, rateLimited ? "telegram_rate_limited" : "telegram_server_error", jobId, leaseHash).run();
      return json(
        { error: rateLimited ? "telegram_rate_limited" : "telegram_temporary_error", retry_after: delay },
        503,
        { "retry-after": String(delay) },
      );
    }
    if (outcome === "rejected") {
      await env.DB.prepare(
        "UPDATE telegram_jobs SET state='failed', lease_until=0, lease_token_hash=NULL, last_error=?, updated_at=unixepoch() WHERE job_id=? AND state='sending' AND lease_token_hash=?",
      ).bind("telegram_rejected_" + String(error.telegramErrorCode || error.httpStatus || "unknown"), jobId, leaseHash).run();
      return json({ error: "telegram_delivery_rejected", retryable: false }, 422);
    }
    await env.DB.prepare(
      "UPDATE telegram_jobs SET state='delivery_unknown', lease_until=0, lease_token_hash=NULL, last_error='delivery_outcome_unknown', updated_at=unixepoch() WHERE job_id=? AND state='sending' AND lease_token_hash=?",
    ).bind(jobId, leaseHash).run();
    return json({ error: "telegram_delivery_unknown" }, 503);
  }
  await env.DB.prepare(
    "UPDATE telegram_jobs SET state='done', lease_until=0, lease_token_hash=NULL, last_error=NULL, updated_at=unixepoch() WHERE job_id=? AND state='sending' AND lease_token_hash=?",
  ).bind(jobId, leaseHash).run();
  return json({ ok: true });
}


export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (request.method === "GET" && url.pathname === "/health") {
      return json({ status: "ok", service: "mr-siavash-el-ir-bot-edge" });
    }
    if (request.method === "GET" && url.pathname === "/ready") {
      let ready = validateTelegramEnvironment(env) === null;
      if (ready) {
        try {
          const probe = await env.DB.prepare("SELECT 1 AS ok").first();
          ready = Number(probe?.ok) === 1;
          if (ready) {
            // LIMIT 0 validates the current D1 contract without reading queue/session rows.
            const schemaProbes = [
              "SELECT client_id, telegram_user_id, credential_ciphertext, access_expires_at, scopes_json, updated_at FROM telegram_sessions LIMIT 0",
              "SELECT update_id, state, lease_until, processed_at, attempts, expires_at, lease_token_hash FROM telegram_processed_updates LIMIT 0",
              "SELECT job_id, update_id, chat_id, telegram_user_id, payload_ciphertext, state, lease_until, lease_token_hash, attempts, created_at, updated_at, available_at, expires_at, last_error FROM telegram_jobs LIMIT 0",
              "SELECT attempt_id, update_id, job_id, channel, outcome, http_status, telegram_error_code, retry_after, error_kind, started_at, completed_at FROM telegram_delivery_attempts LIMIT 0",
              "SELECT nonce_hash, expires_at FROM bridge_nonces LIMIT 0",
              "SELECT review_id, resource_type, resource_id, decision, reason_code, reviewer_fingerprint, reviewed_at FROM telegram_delivery_reviews LIMIT 0",
              "SELECT connection_id_hash, owner_user_id, is_enabled, can_read_messages, can_reply, updated_at FROM telegram_business_connections LIMIT 0",
            ];
            for (const query of schemaProbes) {
              await env.DB.prepare(query).first();
            }
          }
        } catch {
          ready = false;
        }
      }
      return json(
        { status: ready ? "ready" : "not_ready", service: "mr-siavash-el-ir-bot-edge" },
        ready ? 200 : 503,
      );
    }

    if (url.pathname === "/admin/metrics") {
      if (request.method !== "GET") return json({ error: "method_not_allowed" }, 405);
      const monitoringSecret = typeof env.MONITORING_READ_SECRET === "string"
        ? env.MONITORING_READ_SECRET
        : "";
      if (monitoringSecret.length < 32 || monitoringSecret.length > 128) {
        return json({ error: "monitoring_not_configured" }, 503);
      }
      const authorization = request.headers.get("Authorization") || "";
      if (!constantTimeEqual(authorization, `Bearer ${monitoringSecret}`)) {
        return json({ error: "unauthorized" }, 401);
      }
      if (!env.DB || typeof env.DB.prepare !== "function") {
        return json({ error: "service_not_configured" }, 503);
      }
      try {
        const [jobs, updates, attempts] = await Promise.all([
          env.DB.prepare(
            "SELECT state, COUNT(*) AS count FROM telegram_jobs GROUP BY state",
          ).all(),
          env.DB.prepare(
            "SELECT state, COUNT(*) AS count FROM telegram_processed_updates GROUP BY state",
          ).all(),
          env.DB.prepare(
            "SELECT outcome, COUNT(*) AS count, AVG(CASE WHEN completed_at IS NOT NULL AND completed_at >= started_at THEN completed_at - started_at ELSE NULL END) AS avg_duration_seconds FROM telegram_delivery_attempts WHERE started_at >= unixepoch() - 86400 GROUP BY outcome",
          ).all(),
        ]);

        const stateCounts = (rows, allowedStates) => {
          const counts = Object.fromEntries(allowedStates.map((state) => [state, 0]));
          for (const row of Array.isArray(rows?.results) ? rows.results : []) {
            if (!Object.prototype.hasOwnProperty.call(counts, row.state)) continue;
            const count = Number(row.count);
            counts[row.state] = Number.isSafeInteger(count) && count >= 0 ? count : 0;
          }
          return counts;
        };
        const attemptCounts = Object.fromEntries(
          ["started", "delivered", "rejected", "ambiguous"].map((outcome) => [outcome, {
            count: 0,
            average_duration_seconds: null,
          }]),
        );
        for (const row of Array.isArray(attempts?.results) ? attempts.results : []) {
          if (!Object.prototype.hasOwnProperty.call(attemptCounts, row.outcome)) continue;
          const count = Number(row.count);
          const average = row.avg_duration_seconds === null || row.avg_duration_seconds === undefined
            ? null
            : Number(row.avg_duration_seconds);
          attemptCounts[row.outcome] = {
            count: Number.isSafeInteger(count) && count >= 0 ? count : 0,
            average_duration_seconds: Number.isFinite(average) && average >= 0
              ? Math.round(average * 1000) / 1000
              : null,
          };
        }

        return json({
          status: "ok",
          service: "mr-siavash-el-ir-bot-edge",
          generated_at: Math.floor(Date.now() / 1000),
          window_seconds: 86400,
          queues: {
            jobs_by_state: stateCounts(jobs, [
              "pending", "leased", "sending", "delivery_unknown", "done", "failed", "expired",
            ]),
            updates_by_state: stateCounts(updates, [
              "processing", "retry", "sending", "delivery_unknown", "done", "failed", "expired",
            ]),
          },
          delivery_attempts_24h: { by_outcome: attemptCounts },
        });
      } catch {
        return json({ error: "monitoring_query_failed" }, 503);
      }
    }

    if (url.pathname === "/admin/delivery-unknown" || url.pathname === "/admin/delivery-unknown/resolve") {
      const listRequest = url.pathname === "/admin/delivery-unknown" && request.method === "GET";
      const resolveRequest = url.pathname === "/admin/delivery-unknown/resolve" && request.method === "POST";
      if (!listRequest && !resolveRequest) {
        return json({ error: "method_not_allowed" }, 405);
      }
      const reviewSecret = typeof env.DELIVERY_REVIEW_SECRET === "string"
        ? env.DELIVERY_REVIEW_SECRET
        : "";
      if (reviewSecret.length < 32 || reviewSecret.length > 128) {
        return json({ error: "delivery_review_not_configured" }, 503);
      }
      const authorization = request.headers.get("Authorization") || "";
      if (!constantTimeEqual(authorization, `Bearer ${reviewSecret}`)) {
        return json({ error: "unauthorized" }, 401);
      }
      if (!env.DB || typeof env.DB.prepare !== "function") {
        return json({ error: "service_not_configured" }, 503);
      }
      if (listRequest) {
        const parsedLimit = Number(url.searchParams.get("limit") || "20");
        const limit = Number.isSafeInteger(parsedLimit) ? Math.max(1, Math.min(parsedLimit, 50)) : 20;
        try {
          const [jobs, updates, counts] = await Promise.all([
            env.DB.prepare(
              "SELECT job_id AS resource_id, attempts AS queue_attempts, last_error, updated_at AS detected_at, (SELECT COUNT(*) FROM telegram_delivery_attempts a WHERE a.job_id=telegram_jobs.job_id) AS delivery_attempt_count, (SELECT MAX(started_at) FROM telegram_delivery_attempts a WHERE a.job_id=telegram_jobs.job_id) AS last_attempt_at FROM telegram_jobs WHERE state='delivery_unknown' ORDER BY updated_at LIMIT ?",
            ).bind(limit).all(),
            env.DB.prepare(
              "SELECT CAST(update_id AS TEXT) AS resource_id, attempts AS queue_attempts, NULL AS last_error, COALESCE(processed_at, 0) AS detected_at, (SELECT COUNT(*) FROM telegram_delivery_attempts a WHERE a.update_id=telegram_processed_updates.update_id) AS delivery_attempt_count, (SELECT MAX(started_at) FROM telegram_delivery_attempts a WHERE a.update_id=telegram_processed_updates.update_id) AS last_attempt_at FROM telegram_processed_updates WHERE state='delivery_unknown' ORDER BY update_id LIMIT ?",
            ).bind(limit).all(),
            env.DB.prepare(
              "SELECT (SELECT COUNT(*) FROM telegram_jobs WHERE state='delivery_unknown') AS unknown_jobs, (SELECT COUNT(*) FROM telegram_processed_updates WHERE state='delivery_unknown') AS unknown_updates",
            ).first(),
          ]);
          const items = [
            ...(Array.isArray(jobs?.results) ? jobs.results : []).map((item) => ({ resource_type: "job", ...item })),
            ...(Array.isArray(updates?.results) ? updates.results : []).map((item) => ({ resource_type: "update", ...item })),
          ].sort((left, right) => Number(left.detected_at || 0) - Number(right.detected_at || 0)).slice(0, limit);
          return json({
            items,
            total_unknown: Number(counts?.unknown_jobs || 0) + Number(counts?.unknown_updates || 0),
            limit,
            automatic_replay: false,
          });
        } catch {
          return json({ error: "delivery_review_query_failed" }, 503);
        }
      }

      if (typeof env.DB.batch !== "function") {
        return json({ error: "atomic_review_unavailable" }, 503);
      }
      const parsed = await readBoundedJson(request);
      if (!parsed.ok) return json({ error: "invalid_payload" }, parsed.status);
      if (parsed.bytes > 4096) return json({ error: "payload_too_large" }, 413);
      const payload = parsed.value;
      const resourceType = payload?.resource_type;
      const resourceId = typeof payload?.resource_id === "string" ? payload.resource_id : "";
      const decision = payload?.decision;
      const reasonCode = payload?.reason_code;
      const allowedReasons = new Set(["telegram_chat_history_checked", "recipient_confirmation"]);
      if (
        !payload || typeof payload !== "object" || Array.isArray(payload)
        || Object.keys(payload).sort().join(",") !== "decision,reason_code,resource_id,resource_type"
        || !["job", "update"].includes(resourceType)
        || !["confirmed_delivered", "confirmed_not_delivered"].includes(decision)
        || !allowedReasons.has(reasonCode)
        || (resourceType === "job" && !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(resourceId))
        || (resourceType === "update" && (!/^\d{1,20}$/.test(resourceId) || !Number.isSafeInteger(Number(resourceId)) || Number(resourceId) <= 0))
      ) {
        return json({ error: "invalid_resolution" }, 400);
      }
      const nextState = decision === "confirmed_delivered" ? "done" : "failed";
      const marker = "operator_review_" + decision;
      const reviewId = crypto.randomUUID();
      const reviewedAt = Math.floor(Date.now() / 1000);
      const reviewerFingerprint = await sha256Hex(reviewSecret);
      try {
        let statements;
        if (resourceType === "job") {
          statements = [
            env.DB.prepare(
              "UPDATE telegram_jobs SET state=?, lease_until=0, lease_token_hash=NULL, last_error=?, updated_at=? WHERE job_id=? AND state='delivery_unknown' AND NOT EXISTS (SELECT 1 FROM telegram_delivery_reviews WHERE resource_type='job' AND resource_id=telegram_jobs.job_id)",
            ).bind(nextState, marker, reviewedAt, resourceId),
            env.DB.prepare(
              "INSERT INTO telegram_delivery_reviews (review_id, resource_type, resource_id, decision, reason_code, reviewer_fingerprint, reviewed_at) SELECT ?, 'job', job_id, ?, ?, ?, ? FROM telegram_jobs WHERE job_id=? AND state=? AND last_error=? AND NOT EXISTS (SELECT 1 FROM telegram_delivery_reviews WHERE resource_type='job' AND resource_id=telegram_jobs.job_id)",
            ).bind(reviewId, decision, reasonCode, reviewerFingerprint, reviewedAt, resourceId, nextState, marker),
          ];
        } else {
          statements = [
            env.DB.prepare(
              "UPDATE telegram_processed_updates SET state=?, lease_until=0, lease_token_hash=NULL, processed_at=? WHERE update_id=? AND state='delivery_unknown' AND NOT EXISTS (SELECT 1 FROM telegram_delivery_reviews WHERE resource_type='update' AND resource_id=CAST(telegram_processed_updates.update_id AS TEXT))",
            ).bind(nextState, reviewedAt, Number(resourceId)),
            env.DB.prepare(
              "INSERT INTO telegram_delivery_reviews (review_id, resource_type, resource_id, decision, reason_code, reviewer_fingerprint, reviewed_at) SELECT ?, 'update', CAST(update_id AS TEXT), ?, ?, ?, ? FROM telegram_processed_updates WHERE update_id=? AND state=? AND processed_at=? AND NOT EXISTS (SELECT 1 FROM telegram_delivery_reviews WHERE resource_type='update' AND resource_id=CAST(telegram_processed_updates.update_id AS TEXT))",
            ).bind(reviewId, decision, reasonCode, reviewerFingerprint, reviewedAt, Number(resourceId), nextState, reviewedAt),
          ];
        }
        const results = await env.DB.batch(statements);
        if (
          !Array.isArray(results)
          || Number(results[0]?.meta?.changes) !== 1
          || Number(results[1]?.meta?.changes) !== 1
        ) {
          return json({ error: "delivery_unknown_not_resolved" }, 409);
        }
        return json({
          ok: true,
          review_id: reviewId,
          resource_type: resourceType,
          resource_id: resourceId,
          decision,
          state: nextState,
          automatic_replay: false,
        });
      } catch {
        return json({ error: "delivery_review_failed" }, 503);
      }
    }

    if (url.pathname === "/admin/register-webhook") {
      if (request.method !== "POST") return json({ error: "method_not_allowed" }, 405);
      if (!env.WEBHOOK_SETUP_SECRET || String(env.WEBHOOK_SETUP_SECRET).length < 32) {
        return json({ error: "setup_not_configured" }, 503);
      }
      const authorization = request.headers.get("Authorization") || "";
      if (!constantTimeEqual(authorization, `Bearer ${env.WEBHOOK_SETUP_SECRET}`)) {
        return json({ error: "unauthorized" }, 401);
      }
      if (validateTelegramEnvironment(env)) return json({ error: "service_not_configured" }, 503);
      try {
        const info = await registerWebhook(env);
        return json({
          ok: true,
          webhook_registered: true,
          webhook_url: getTelegramWebhookUrl(env),
          pending_update_count: Number(info.pending_update_count || 0),
        });
      } catch {
        return json({ error: "webhook_registration_failed" }, 502);
      }
    }

    if (url.pathname === "/telegram/webhook") {
      if (request.method !== "POST") return json({ error: "method_not_allowed" }, 405);
      const configError = validateTelegramEnvironment(env);
      if (configError) return json({ error: "service_not_configured" }, 503);
      const receivedSecret = request.headers.get("X-Telegram-Bot-Api-Secret-Token") || "";
      if (!constantTimeEqual(receivedSecret, env.TELEGRAM_WEBHOOK_SECRET)) {
        return json({ error: "unauthorized" }, 403);
      }
      const parsed = await readBoundedJson(request);
      if (!parsed.ok) return json({ error: "invalid_payload" }, parsed.status);
      const update = parsed.value;
      if (!Number.isSafeInteger(update.update_id) || update.update_id < 0) return json({ ok: true });
      let claim;
      let claimState;
      try {
        claim = await claimUpdate(env, update.update_id);
        claimState = typeof claim === "string" ? claim : claim?.state;
        if (claimState === "done") return json({ ok: true, duplicate: true });
        if (claimState === "unknown") return json({ ok: true, delivery_unknown: true });
        if (claimState === "failed") return json({ ok: true, failed: true });
        if (claimState === "expired") return json({ ok: true, expired: true });
        if (claimState === "busy") return json({ error: "update_in_progress" }, 503);
        const leaseToken = claim.leaseToken;
        await handleTelegramUpdate(env, update, leaseToken);
        if (!(await completeUpdate(env, update.update_id, leaseToken))) {
          return json({ error: "update_lease_lost" }, 503);
        }
        return json({ ok: true });
      } catch (error) {
        if (claimState === "claimed" && error instanceof WebhookLeaseLostError) {
          return json({ error: "update_lease_lost" }, 503);
        }
        const leaseToken = claim?.leaseToken;
        const leaseHash = typeof leaseToken === "string" ? await sha256Hex(leaseToken) : null;
        if (claimState === "claimed" && error instanceof TelegramDeliveryError && error.outcome === "ambiguous") {
          try {
            await env.DB.prepare(
              "UPDATE telegram_processed_updates SET state='delivery_unknown', lease_until=0, lease_token_hash=NULL WHERE update_id=? AND state='sending' AND lease_token_hash=?",
            ).bind(update.update_id, leaseHash).run();
            return json({ ok: true, delivery_unknown: true });
          } catch { /* leave sending leased; expiry quarantines it */ }
        }
        if (claimState === "claimed" && error instanceof TelegramDeliveryError && error.outcome === "rejected") {
          try {
            const attempt = await env.DB.prepare(
              "SELECT attempts FROM telegram_processed_updates WHERE update_id=? AND lease_token_hash=?",
            ).bind(update.update_id, leaseHash).first();
            const attempts = Number(attempt?.attempts || 1);
            const retryableRejection = error.telegramErrorCode === 429
              || (error.httpStatus !== null && error.httpStatus >= 500)
              || (error.telegramErrorCode !== null && error.telegramErrorCode >= 500);
            if (retryableRejection && attempts < MAX_DELIVERY_ATTEMPTS) {
              const delay = retryDelaySeconds(attempts, error.retryAfterSeconds);
              const reason = error.telegramErrorCode === 429 ? "rate_limited" : "telegram_server_error";
              await env.DB.prepare(
                "UPDATE telegram_processed_updates SET state='retry', lease_until=unixepoch()+?, lease_token_hash=NULL WHERE update_id=? AND state='sending' AND lease_until >= unixepoch() AND lease_token_hash=?",
              ).bind(delay, update.update_id, leaseHash).run();
              console.error(JSON.stringify({ event: "telegram_update_retry_scheduled", attempt: attempts, retry_after: delay, reason }));
              return json({ error: "temporary_failure" }, 503, { "retry-after": String(delay) });
            }
            await env.DB.prepare(
              "UPDATE telegram_processed_updates SET state='failed', lease_until=0, lease_token_hash=NULL, processed_at=unixepoch() WHERE update_id=? AND state='sending' AND lease_until >= unixepoch() AND lease_token_hash=?",
            ).bind(update.update_id, leaseHash).run();
            return json({ ok: true, failed: true });
          } catch { /* leave sending leased; expiry quarantines it */ }
        } else if (claimState === "claimed") {
          try {
            const attempt = await env.DB.prepare("SELECT attempts FROM telegram_processed_updates WHERE update_id=? AND lease_token_hash=?").bind(update.update_id, leaseHash).first();
            await releaseUpdate(env, update.update_id, leaseToken, Number(attempt?.attempts || 1));
          } catch { /* lease expires */ }
        }
        const reason = error instanceof TelegramDeliveryError ? error.errorKind : "internal_error";
        console.error(JSON.stringify({ event: "telegram_update_failed", reason }));
        return json({ error: "temporary_failure" }, 503);
      }
    }

    if (url.pathname === "/bridge/pull" || url.pathname === "/bridge/complete") {
      if (request.method !== "POST") return json({ error: "method_not_allowed" }, 405);
      if (validateBridgeEnvironment(env) || !env.DB || typeof env.DB.prepare !== "function") {
        return json({ error: "service_not_configured" }, 503);
      }
      const parsed = await readBoundedJson(request);
      if (!parsed.ok) return json({ error: "invalid_payload" }, parsed.status);
      try {
        if (!(await bridgeSignatureValid(request, parsed.bytes, env))) return json({ error: "unauthorized" }, 401);
        if (url.pathname === "/bridge/pull") return json(await bridgePull(env));
        return await bridgeComplete(env, parsed.value);
      } catch (error) {
        const reason = error instanceof TelegramDeliveryError ? error.errorKind : "internal_error";
        console.error(JSON.stringify({ event: "bridge_request_failed", route: url.pathname, reason }));
        return json({ error: "temporary_failure" }, 503);
      }
    }

    return json({ error: "not_found" }, 404);
  },

  async scheduled(_event, env) {
    if (!env.DB || typeof env.DB.prepare !== "function") return;
    await Promise.all([
      env.DB.prepare("UPDATE telegram_processed_updates SET state='delivery_unknown', lease_until=0, lease_token_hash=NULL WHERE state='sending' AND lease_until < unixepoch()").run(),
      env.DB.prepare("UPDATE telegram_processed_updates SET state='expired', lease_until=0, lease_token_hash=NULL, processed_at=unixepoch() WHERE state IN ('processing','retry') AND expires_at > 0 AND expires_at <= unixepoch() AND lease_until < unixepoch()").run(),
      env.DB.prepare("UPDATE telegram_processed_updates SET state='failed', lease_until=0, lease_token_hash=NULL, processed_at=unixepoch() WHERE state IN ('processing','retry') AND attempts >= ? AND expires_at > unixepoch() AND lease_until < unixepoch()").bind(MAX_DELIVERY_ATTEMPTS).run(),
      env.DB.prepare("UPDATE telegram_jobs SET state='delivery_unknown', lease_until=0, lease_token_hash=NULL, last_error='expired_sending_lease', updated_at=unixepoch() WHERE state='sending' AND lease_until < unixepoch()").run(),
      env.DB.prepare("UPDATE telegram_jobs SET state='expired', lease_until=0, lease_token_hash=NULL, last_error='job_ttl_elapsed', updated_at=unixepoch() WHERE state IN ('pending','leased') AND expires_at <= unixepoch() AND lease_until < unixepoch()").run(),
      env.DB.prepare("UPDATE telegram_jobs SET state='failed', lease_until=0, lease_token_hash=NULL, last_error='retry_limit_reached', updated_at=unixepoch() WHERE state IN ('pending','leased') AND attempts >= ? AND available_at <= unixepoch() AND lease_until < unixepoch()").bind(MAX_DELIVERY_ATTEMPTS).run(),
      env.DB.prepare("DELETE FROM telegram_processed_updates WHERE state IN ('done','failed','expired') AND processed_at < unixepoch()-2592000").run(),
      env.DB.prepare("DELETE FROM telegram_jobs WHERE state IN ('done','failed','expired') AND updated_at < unixepoch()-2592000").run(),
      env.DB.prepare("DELETE FROM telegram_delivery_attempts WHERE started_at < unixepoch()-2592000 AND NOT EXISTS (SELECT 1 FROM telegram_jobs WHERE telegram_jobs.job_id=telegram_delivery_attempts.job_id AND telegram_jobs.state='delivery_unknown') AND NOT EXISTS (SELECT 1 FROM telegram_processed_updates WHERE telegram_processed_updates.update_id=telegram_delivery_attempts.update_id AND telegram_processed_updates.state='delivery_unknown')").run(),
      env.DB.prepare("DELETE FROM bridge_nonces WHERE expires_at < unixepoch()").run(),
    ]);
  },
};
