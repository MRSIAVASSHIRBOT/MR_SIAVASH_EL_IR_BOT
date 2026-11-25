# Cloudflare Telegram Edge

این راهنما مربوط به Worker همین مخزن است. برای آزمایش از Worker و D1 جداگانهٔ توسعه استفاده کن؛ هیچ‌یک از نمونه‌های این سند مجوز تغییر منابع تولید نیست.

## معماری و قرارداد اتصال

```text
Telegram webhook
      │ HTTPS + secret token
      ▼
Cloudflare Worker ── encrypted jobs / state ──► D1
      ▲                                        │
      │ signed HMAC pull / complete            │
      └──────────── EL_AI Bridge Consumer ◄────┘
                         │
                         │ scoped Telegram integration API
                         ▼
                    MR_SIAVASH_HUB_AI
```

- Worker تنها ورودی عمومی Telegram است؛ توکن Bot API و Webhook secret فقط در Cloudflare Secrets می‌مانند.
- Worker پیام‌های مجاز را با AES-256-GCM رمز می‌کند و در D1 صف می‌کند. متن پیام در log نوشته نمی‌شود.
- مصرف‌کنندهٔ توصیه‌شده در `MR_SIAVASH_EL_AI` با `TELEGRAM_TRANSPORT=cloudflare_bridge` کار می‌کند. این مصرف‌کننده درخواست‌های خروجی HMAC-signed به `/bridge/pull` و `/bridge/complete` می‌فرستد؛ هیچ listener عمومی روی EL_AI یا Hub ایجاد نمی‌شود.
- EL_AI فقط فرمان‌هایی را می‌پذیرد که در `BRIDGE_OWNER_COMMANDS` allowlist شده‌اند و مالک Telegram را دوباره بررسی می‌کند. درخواست‌های Hub از مسیر APIهای اختصاصی `/integrations/telegram` و scope/policy خود Hub عبور می‌کنند.
- `/pair CODE` از کانال رمز‌شدهٔ Bridge عبور می‌کند؛ access/refresh tokenهای Hub در EL_AI از طریق OS Keyring نگهداری می‌شوند. Secret مشترک Bridge باید در secret store دو محیط تنظیم شود.
- `bridge.py` در این مخزن مسیر سازگاری قدیمی Local Bridge است؛ برای اتصال جدید EL_AI، مصرف‌کنندهٔ موجود در مخزن `MR_SIAVASH_EL_AI` را انتخاب کن.

## قرارداد پیام و Job

Payloadهای پشتیبانی‌شدهٔ ورودی Worker:

| فرمان | Payload صف |
|---|---|
| `/pair CODE` | `{ command: "pair", pairing_code }` |
| `/hub` یا `/status` | `{ command: "status" }` |
| `/tasks` | `{ command: "tasks" }` |
| سایر فرمان‌های allowlistشدهٔ EL_AI | `{ command: "dispatch", text }` |

`dispatch.text` همان فرمان اصلی Telegram است؛ Worker علاوه بر allowlist، ورودی `/task` و UUID در `/taskresult` را اعتبارسنجی می‌کند. مصرف‌کنندهٔ EL_AI نیز payload را با schema دقیق، شناسهٔ مالک و allowlist خودش بررسی می‌کند.

قرارداد خروجی صف: `POST /bridge/pull` با پاسخ `{ job: null }` یا `{ job: { job_id, update_id, chat_id, telegram_user_id, payload, attempts, lease_token } }`. تکمیل با `POST /bridge/complete` و `{ job_id, lease_token, reply }` انجام می‌شود. `job_id` یک UUID و `lease_token` یک توکن تصادفی ۳۲‌بایتی hex است؛ D1 فقط hash توکن lease را نگه می‌دارد. درخواست‌ها شامل timestamp، nonce یک‌بارمصرف، HTTP method، path و hash بدنه در HMAC-SHA256 هستند.

Hub خودش مرجع نهایی مجوز است: `tasks:read`، `tasks:result` و `tasks:create` باید صریحاً در pairing grant شوند. ثبت Task با کلید idempotency پایدار انجام می‌شود؛ Hub درخواست تکراری را deduplicate می‌کند و سیاست ریسک/approval را دور نمی‌زند.

## Delivery State Machine

```text
pending ──claim──► leased ──begin send──► sending ──confirmed──► done
   ▲                  │                       │
   │                  └──lease expired───────┘ (before send only)
   │                                          │
   └── explicit Telegram rejection / 429 ────┘

processing / retry ──safe retry──► processing
        │
        ├── TTL elapsed ──► expired
        ├── retry budget exhausted ──► failed
        └── send started + unknown outcome ──► delivery_unknown
```

- `MAX_DELIVERY_ATTEMPTS` برابر ۸ است؛ Jobها و Updateها پس از ۷ روز منقضی می‌شوند و تأخیر Retry نمایی و محدود است.
- Telegram `429` با `parameters.retry_after` زمان‌بندی می‌شود؛ پاسخ ردّ صریح و retryable تنها در محدودهٔ retry budget دوباره صف می‌شود.
- Timeout، خطای شبکه، پاسخ ناقص/نامعتبر، یا failure هنگام finalize کردن D1 پس از send، «نامشخص» است. چنین کاری به `delivery_unknown` می‌رود و خودکار replay نمی‌شود.
- `delivery_unknown` باید دستی و با بررسی گفت‌وگوی Telegram و پیام مقصد تعیین تکلیف شود. Retry کور ممکن است پیام تکراری بسازد؛ این وضعیت در cleanup حذف نمی‌شود.
- هر تلاش در `telegram_delivery_attempts` با channel، outcome، HTTP status، Telegram error code، `retry_after` و زمان‌ها ثبت می‌شود.

## D1 Schema و Migration

### دیتابیس تازه

برای دیتابیس خالی، `cloudflare/schema.sql` آخرین schema را می‌سازد. آن را روی دیتابیس موجود به‌عنوان migration اجرا نکن.

### دیتابیس موجود از schema قدیمی مخزن

قبل از هر تغییر remote، از D1 export/backup بگیر و محتوای backup را بررسی کن. Migrationها باید دقیقاً به‌ترتیب اجرا شوند:

1. `cloudflare/migrations/0002_delivery_unknown.sql` وضعیت `delivery_unknown` را اضافه می‌کند.
2. `cloudflare/migrations/0003_delivery_retry_policy.sql` stateهای `failed` و `expired`، شمارندهٔ attempts، TTL، `available_at`، `last_error` و جدول attempt audit را اضافه می‌کند.
3. `cloudflare/migrations/0004_webhook_update_lease_fencing.sql` ستون nullable `lease_token_hash` را اضافه می‌کند تا فقط مالک فعلی lease بتواند وضعیت webhook update را تغییر دهد. رکوردهای موجود با مقدار NULL حفظ می‌شوند و هر claim جدید hash توکن خودش را ثبت می‌کند. این تغییر افزایشی است؛ rollback کد Worker قدیمی می‌تواند ستون اضافی را نادیده بگیرد.
4. `cloudflare/migrations/0005_delivery_unknown_operator_review.sql` جدول append-only برای ثبت تصمیم دستی دربارهٔ `delivery_unknown` ایجاد می‌کند. هر منبع (job یا webhook update) فقط یک تصمیم نهایی دارد؛ migration هیچ رکورد صف یا ciphertext را تغییر نمی‌دهد.
5. `cloudflare/migrations/0006_business_connections.sql` یک registry حداقلی برای اتصال Business ایجاد می‌کند. شناسهٔ اتصال به‌صورت SHA-256 hash ذخیره می‌شود؛ فقط شناسهٔ مالک و سه وضعیت مجوز/فعال‌بودن ذخیره می‌شوند.

Migration شمارهٔ ۰۰۰۳ رکوردهای قبلی، ciphertextها و stateهای قرنطینه را حفظ می‌کند. بعد از اجرای هر migration، تعداد رکوردها و stateها را بررسی کن. تا زمانی که داده‌های `delivery_unknown` تعیین تکلیف نشده‌اند، constraint قدیمی را برنگردان.

نمونهٔ اجرای local روی دیتابیس توسعه:

```powershell
Copy-Item cloudflare/wrangler.dev.jsonc.example cloudflare/wrangler.dev.jsonc
# ابتدا در فایل محلی، شناسهٔ D1 توسعه و URL توسعه را تنظیم کن.
npx wrangler d1 execute mr-siavash-el-ir-bot-dev-state --local --file cloudflare/schema.sql --config cloudflare/wrangler.dev.jsonc
```

برای دیتابیس موجود، اجرای remote فقط پس از backup تأییدشده، بررسی environment/Database ID و هماهنگی deployment مجاز است. در این کار هیچ Migration روی D1 زنده اجرا نشده است.

## Environment و Secrets

### Variables غیرمحرمانهٔ Worker

- `ALLOWED_TELEGRAM_USER_ID`: شناسهٔ عددی مالک؛ فقط پیام خصوصی همین مالک پردازش می‌شود.
- `TELEGRAM_WEBHOOK_URL`: URL عمومی HTTPS همین Worker با مسیر دقیق `/telegram/webhook`؛ URL نباید username، password، query یا fragment داشته باشد.
- `HUB_CLIENT_ID`: UUID پایدار client، در صورت نیاز.

### Cloudflare Secrets

- `TELEGRAM_BOT_TOKEN`: اجباری برای تماس با Telegram Bot API.
- `TELEGRAM_WEBHOOK_SECRET`: اجباری برای اعتبارسنجی هدر Telegram.
- `QUEUE_ENCRYPTION_KEY`: دقیقاً ۳۲ بایت تصادفی، با Base64URL بدون padding؛ لازم برای صف Bridge.
- `DELIVERY_REVIEW_SECRET`: secret مستقل ۳۲ تا ۱۲۸ کاراکتری برای endpoint بازبینی قرنطینه؛ فقط در Cloudflare Secret Store و با دسترسی محدود نگهداری شود.
- `MONITORING_READ_SECRET`: secret مستقل ۳۲ تا ۱۲۸ کاراکتری برای endpoint فقط‌خواندنی metrics؛ با Secret مربوط به بازبینی قرنطینه مشترک نباشد و فقط در Cloudflare Secret Store نگهداری شود.
- `BRIDGE_SHARED_SECRET`: حداقل ۳۲ کاراکتر تصادفی؛ باید با `TELEGRAM_BRIDGE_SHARED_SECRET` در EL_AI یکسان باشد.
- `WEBHOOK_SETUP_SECRET`: اختیاری و موقت، فقط برای endpoint ثبت webhook؛ پس از ثبت موفق حذف شود.

هیچ Secret را در Git، `.env.example`، فایل Wrangler نمونه، Issue، log یا پیام Telegram قرار نده. نمونهٔ توسعه عمداً placeholder دارد و از منابع تولید جدا است.

### متغیرهای EL_AI

برای مصرف‌کنندهٔ `MR_SIAVASH_EL_AI`، موارد زیر را مطابق `src/el_ai/config.py` تنظیم کن:

```dotenv
TELEGRAM_TRANSPORT=cloudflare_bridge
TELEGRAM_BRIDGE_URL=https://YOUR_DEV_WORKER_HOST
TELEGRAM_BRIDGE_SHARED_SECRET=<same-secret-as-BRIDGE_SHARED_SECRET>
TELEGRAM_OWNER_IDS=<numeric-owner-id>
HUB_INTEGRATION_ENABLED=true
HUB_API_BASE_URL=http://127.0.0.1:8000
```

URL عمومی Bridge باید HTTPS باشد. Hub محلی باید روی loopback بماند؛ Hub راه‌دور فقط با HTTPS و opt-in صریح `HUB_ALLOW_REMOTE=true` قابل استفاده است. برای اجرای `cloudflare_bridge`، EL_AI به `TELEGRAM_OWNER_IDS` و `HUB_INTEGRATION_ENABLED=true` نیاز دارد. توکن Telegram در EL_AI لازم نیست؛ Worker آن را نگه می‌دارد.

## Worker Configuration و Deployment

`cloudflare/wrangler.dev.jsonc.example` الگوی توسعه است: نام Worker و D1 مستقل، Workers Observability فعال و Cron روزانه. شناسهٔ all-zero در نمونه placeholder است و باید قبل از اجرا با شناسهٔ دیتابیس توسعه جایگزین شود. فایل محلی `wrangler.dev.jsonc` و `.dev.vars` در Git نادیده گرفته می‌شوند.

برای ساخت محیط dev:

1. یک D1 مستقل برای dev بساز و فقط شناسهٔ همان D1 را در فایل محلی Wrangler وارد کن.
2. مقدار `TELEGRAM_WEBHOOK_URL` را بعد از مشخص شدن hostname توسعه، روی مسیر `/telegram/webhook` قرار بده.
3. Secretها را با `wrangler secret put` در محیط dev ثبت کن؛ هیچ Secret را به `vars` منتقل نکن.
4. ابتدا schema را روی D1 محلی اعمال کن، سپس `npm run test:worker` را اجرا کن.
5. Worker را فقط با config توسعه اجرا/منتشر کن و webhook را فقط برای bot آزمایشی ثبت کن.

Cloudflare resources، Worker name یا D1 ID تولید را از این فایل نمونه کپی نکن. Deployment واقعی به backup، migration تأییدشده، secrets و acceptance test مستقل نیاز دارد.

## B11 — بازبینی دستی قرنطینهٔ ارسال

- `GET /admin/delivery-unknown?limit=20` فهرست metadata-only از Jobها و Updateهای `delivery_unknown` را برمی‌گرداند؛ سقف هر پاسخ ۵۰ مورد است. شناسهٔ مالک/چت، متن پیام، ciphertext و credential هرگز در خروجی نیست.
- `POST /admin/delivery-unknown/resolve` فقط با `Authorization: Bearer DELIVERY_REVIEW_SECRET` و body محدود به ۴ KiB پذیرفته می‌شود. فیلدهای مجاز: `resource_type`، `resource_id`، `decision` و `reason_code`.
- تصمیم‌ها: `confirmed_delivered` رکورد را به `done` و `confirmed_not_delivered` آن را به `failed` می‌برد. دلیل فقط یکی از `telegram_chat_history_checked` یا `recipient_confirmation` است.
- انتقال وضعیت و درج `telegram_delivery_reviews` در یک `D1.batch` انجام می‌شود؛ stale record با 409 رد می‌شود و هر resource فقط یک review دارد.
- این API هیچ‌گاه state را به `pending` یا `retry` برنمی‌گرداند. حتی تصمیم «نرسیده» نیز resend انجام نمی‌دهد؛ مالک باید درخواست جدید را خودش آغاز کند.
- `reviewer_fingerprint` هش secret پیکربندی‌شده است و **هویت فردی** اپراتور را اثبات نمی‌کند. Secret باید اختصاصی و با دسترسی محدود باشد؛ logها فقط نتیجهٔ عملیاتی را ثبت می‌کنند، نه secret یا payload را.
- پیش از تصمیم، اپراتور باید تاریخچهٔ گفت‌وگوی Telegram یا تأیید گیرنده را بررسی کند. موردی که شواهد کافی ندارد باید در `delivery_unknown` باقی بماند.

راهنمای کامل: [Delivery quarantine review](../docs/operations/delivery-quarantine-review.md).

## Telegram Business Bot (مرحلهٔ محدود و آزمایشی)

Worker اکنون updateهای `business_connection` و `business_message` را نیز دریافت می‌کند. دریافت پیام Business به‌تنهایی برای فعال‌شدن پردازش کافی نیست:

- اتصال فقط وقتی ثبت می‌شود که `business_connection.user.id` با `ALLOWED_TELEGRAM_USER_ID` برابر باشد.
- رکورد D1 فقط hash شناسهٔ اتصال، شناسهٔ مالک و وضعیت‌های `is_enabled`، `can_read_messages` و `can_reply` را نگه می‌دارد؛ شناسهٔ خام اتصال یا متن گفتگو ذخیره نمی‌شود.
- پردازش پیام Business فقط برای گفتگوی خصوصی و شناسه‌هایی که صریحاً در متغیر عادی Worker با نام `BUSINESS_ALLOWED_CHAT_IDS` به‌صورت فهرست جداشده با کاما تعیین شده‌اند فعال می‌شود. مقدار خالی یعنی هیچ گفتگوی Business پردازش نمی‌شود.
- فقط پیام متنی و فرمان‌های محدود `/start`، `/help` و `/status` پاسخ دریافت می‌کنند. پیام رسانه‌ای، متن آزاد، فرمان ناشناخته و پیام ربات‌ها پردازش نمی‌شوند.
- پاسخ از طریق Bot API و با `business_connection_id` همان اتصال ارسال می‌شود. هیچ حساب کاربری یا نشست MTProto در این مسیر استفاده نمی‌شود.
- ارسال پیام هوشمند، انتقال متن گفتگو به EL_AI/Hub، و مدیریت سایر گفتگوها هنوز پیاده‌سازی یا فعال نشده‌اند.

این پیاده‌سازی روی شاخهٔ توسعه است و هنوز روی Worker یا D1 زنده deploy/migrate نشده است. پیش از فعال‌سازی باید allowlist را با شناسهٔ دقیق و رضایت‌مندانهٔ گفتگوهای آزمایشی تنظیم کرد و migration شمارهٔ ۰۰۰۶ را فقط در D1 توسعه اجرا کرد.

## Health، Monitoring و Logging

- `GET /health` liveness است و عمداً هیچ جزئیات پیکربندی یا Secret برنمی‌گرداند.
- `GET /admin/metrics` فقط با `Authorization: Bearer MONITORING_READ_SECRET` کار می‌کند و شمارش state صف‌ها و outcome/میانگین زمان تلاش‌های ۲۴ ساعت اخیر را برمی‌گرداند؛ این endpoint read-only است و هیچ شناسهٔ کاربر/چت/Job، متن، payload، یا جزئیات خطا را خروجی نمی‌دهد. Secret آن مستقل از `DELIVERY_REVIEW_SECRET` است.
- `GET /ready` readiness است: URL معتبر webhook، token، webhook secret، owner ID، D1 binding و `SELECT 1` را بررسی می‌کند؛ سپس با هفت query ثابت `LIMIT 0` وجود جدول‌ها و ستون‌های موردنیاز session، queue، delivery attempts، nonce، delivery review و Business connection را بدون خواندن هیچ ردیفی اعتبارسنجی می‌کند. نبود migration یا schema ناقص فقط پاسخ عمومی `not_ready` می‌دهد و نام جدول/ستون افشا نمی‌شود. Secretهای اختیاری Bridge شرط readiness لبه نیستند.
- Worker structured log eventهایی مانند `telegram_update_failed` و `bridge_request_failed` را می‌نویسد؛ متن پیام، pairing code، token، payload و Telegram `update_id` در log قرار نمی‌گیرند. `update_id` فقط در D1 برای deduplication و recovery باقی می‌ماند.
- D1 جدول `telegram_delivery_attempts` مرجع audit ارسال است. state فعلی صف از `telegram_processed_updates` و `telegram_jobs` قابل مشاهده است.
- Wrangler sample، Workers Observability را برای logs/traces فعال می‌کند. در داشبورد Cloudflare نرخ 4xx/5xx، CPU، invocation، D1 errors و Cron failures را پایش کن.
- مصرف‌کنندهٔ محلی Bridge هر ۶۰ ثانیه metrics تجمیعی process-local با شمارنده‌های `poll_attempts`، `idle_polls`، `jobs_completed`، `handler_failures`، `transport_failures` و `shutdowns` را log می‌کند. این شمارنده‌ها با restart صفر می‌شوند و برای billing یا حسابداری durable نیستند؛ هیچ owner/chat/job ID، متن پیام، payload، پاسخ Hub یا credential وارد metric نمی‌شود.
- `GET /health` یا `/ready` به‌تنهایی وجود webhook فعال، Hub pairing، مجوزهای task، OS Keyring یا round-trip واقعی را اثبات نمی‌کند.

## Worker Lifecycle و Recovery

مصرف‌کنندهٔ EL_AI در shutdown سیگنال توقف می‌گیرد، pull/handler در حال اجرا را cancel می‌کند و Job را ack نمی‌کند تا lease آن منقضی و دوباره قابل claim شود. خطای transport با backoff محدود مدیریت می‌شود. Cron Worker هم lease منقضی‌شدهٔ `sending` را به `delivery_unknown` می‌برد، Jobهای TTL-expired را `expired` و exhausted را `failed` می‌کند و داده‌های terminal قدیمی را پس از ۳۰ روز پاک می‌کند؛ `delivery_unknown` هرگز با cleanup عادی حذف نمی‌شود.

## Acceptance checklist

- Migrationها روی D1 جداگانهٔ توسعه و با آزمون حفظ داده تأیید شوند.
- `npm run test:worker`، تست‌های Python EL_AI و Hub و ممیزی امنیتی CI سبز باشند.
- Webhook آزمایشی با `/start`، `/pairinfo` و `/pair` بررسی شود.
- EL_AI با pairing واقعی و فقط scopeهای لازم، `/hub`، `/tasks` و یک Task کم‌ریسک را end-to-end پردازش کند.
- یک مسیر Telegram 429 و یک نتیجهٔ مبهم در محیط تست بررسی شود؛ مسیر مبهم نباید replay خودکار کند.
- B11: secret نامعتبر باید پیش از D1 رد شود؛ فهرست قرنطینه metadata-only باشد؛ تصمیم دستی و audit اتمیک شوند؛ stale review برابر 409 و هیچ تصمیمی replay خودکار نسازد. readiness هم باید با schema کامل 200 و با جدول/ستون یا migration مفقود 503 بدهد، بدون افشای جزئیات داخلی.
- تنها پس از ثبت شواهد بالا، plan مستقل برای backup/migration/deployment تولید تهیه شود.

در این شاخه تست‌های CI و شبیه‌سازی E2E انجام می‌شوند؛ ارسال واقعی Telegram، اتصال live به Hub، تغییر D1 تولید و deployment در این تغییرات اجرا نشده‌اند.