# MR_SIAVASH_EL_IR_BOT

ربات تلگرام با لایهٔ Cloudflare Worker، صف پایدار D1 و اتصال امضاشده به مصرف‌کنندهٔ Bridge در `MR_SIAVASH_EL_AI` و سپس APIهای مجاز `MR_SIAVASH_HUB_AI`.

## معماری

- Telegram فقط به Cloudflare Worker از طریق HTTPS webhook متصل می‌شود.
- Worker پیام‌های مالک را اعتبارسنجی می‌کند، payload را با AES-256-GCM رمز می‌کند و Job را در D1 ذخیره می‌کند.
- EL_AI در حالت `TELEGRAM_TRANSPORT=cloudflare_bridge` با HMAC-SHA256 و nonce یک‌بارمصرف Job را از Worker می‌گیرد و پس از پردازش، نتیجه را به مسیر completion می‌فرستد.
- EL_AI فرمان را با allowlist و شناسهٔ مالک کنترل می‌کند و از HubClient و APIهای اختصاصی `/integrations/telegram` استفاده می‌کند؛ Hub همچنان scope، مالکیت، idempotency، policy و approval را کنترل می‌کند.
- EL_AI می‌تواند Hub محلی را از طریق `127.0.0.1` فراخوانی کند. هیچ پورت Hub عمومی یا tunnel ایجاد نمی‌شود.
- اعتبارنامه‌های pairing مربوط به Hub در EL_AI از طریق OS Keyring ذخیره می‌شوند. Secret مشترک Bridge در secret store دو runtime نگهداری می‌شود.

## Delivery و جلوگیری از Duplicate

- Jobها از `pending` به `leased` و سپس `sending` می‌روند؛ فقط پاسخ موفق تأییدشده به `done` ختم می‌شود.
- تعداد تلاش محدود به ۸ و TTL پیش‌فرض Job/Update هفت روز است. پاسخ Telegram 429 با `retry_after` و backoff محدود زمان‌بندی می‌شود.
- Timeout، خطای شبکه، پاسخ نامعتبر و شکست نهایی‌سازی D1 پس از send به `delivery_unknown` منتهی می‌شود؛ چنین پیام‌هایی هرگز خودکار دوباره ارسال نمی‌شوند.
- هر ارسال در `telegram_delivery_attempts` audit می‌شود و Cron داده‌های terminal قدیمی را پس از ۳۰ روز نگه‌داری/پاک‌سازی می‌کند. `delivery_unknown` از cleanup مستثناست.
- Hub با idempotency key پایدار از Taskهای تکراری جلوگیری می‌کند و policy/approval را دور نمی‌زند.

## قابلیت‌های فعلی

- `/start`، `/help`، `/id` و `/pairinfo` در Worker اجرا می‌شوند.
- `/pair CODE`، `/hub`، `/tasks` و فرمان‌های موجود در allowlist در مسیر Bridge رمزنگاری‌شده پردازش می‌شوند.
- `/task TYPE | DESCRIPTION` و `/taskresult UUID` در مرز Worker اعتبارسنجی می‌شوند و در EL_AI/Hub دوباره کنترل scope و policy می‌شوند.
- حالت محلی Long Polling برای توسعه و bootstrap حفظ شده است؛ آن را هم‌زمان با Webhook همان token اجرا نکن.
- فایل تاریخی `bot_server.py` در نسخهٔ فعلی به یک guard کاملاً غیرفعال و بدون side effect تبدیل شده است؛ اجرای مستقیم آن با کد خروج ۲ متوقف می‌شود و import آن نیز هیچ شبکه، نصب وابستگی یا ساخت فایل/دیتابیسی انجام نمی‌دهد. نسخهٔ قبلی فقط در تاریخچهٔ Git باقی مانده است.

## راه‌اندازی توسعه

نیازمندی‌ها: Python 3.11 یا 3.12، Node.js 22، و یک D1 توسعهٔ مجزا.

```powershell
Copy-Item .env.example .env
python -m pip install -r requirements.txt
npm run test:worker
python -m compileall -q bot.py bridge.py self_core.py scripts tests
python -m unittest discover -s tests -v
```

برای پیکربندی مستقل Cloudflare توسعه، `cloudflare/wrangler.dev.jsonc.example` را به `cloudflare/wrangler.dev.jsonc` کپی کن، شناسهٔ D1 توسعه و hostname را جایگزین کن و Secretها را فقط با Wrangler Secret Store اضافه کن. فایل محلی در `.gitignore` قرار دارد.

راهنمای Migrationهای D1، تنظیم Worker، متغیرهای EL_AI، health/readiness، پایش و acceptance checklist در [`cloudflare/README.md`](cloudflare/README.md) است.


## Runtime و Docker

- اجرای پیش‌فرض Docker از ورودی موجود و قابل‌پشتیبانی `bot.py` استفاده می‌کند؛ فایل اصلی بدون پسوند `MR_SIAVASH_EL_IR_BOT` عمداً بازنویسی یا حذف نشده و تا پایان اصلاح syntax و entrypoint نباید هدف اجرای Docker باشد.
- `docker-compose.yml` از `.env` استفاده می‌کند؛ ابتدا `.env.example` را به `.env` کپی کن و فقط مقادیر لازم را در فایل محلی وارد کن. پورت healthcheck فقط روی loopback کانتینر bind می‌شود و به میزبان publish نمی‌شود.
- `self_core.py` نشست Telethon را از OS Keyring می‌خواند/در آن ذخیره می‌کند. مقدار legacy موجود در SQLite خودکار خوانده یا حذف نمی‌شود؛ متد `migrate_legacy_session_to_keyring(confirmed=True)` فقط پس از فراخوانی صریح، کپی موفق و تأیید خواندن از Keyring، نسخهٔ plaintext قدیمی را جابه‌جا می‌کند.
- مسیر `self_core.py` هنوز از فایل اصلی یکپارچه جداست؛ اتصال نهایی این ماژول به فایل اصلی پس از پایان دیباگ و بررسی قراردادهای آن انجام می‌شود.

## Business Bot

- Worker از updateهای `business_connection` و `business_message` پشتیبانی محدود دارد. برای فعال‌شدن پردازش باید `BUSINESS_ALLOWED_CHAT_IDS` در متغیرهای Worker با شناسه‌های دقیق گفتگوهای آزمایشی تنظیم شود؛ مقدار پیش‌فرض خالی است و هیچ گفتگویی پردازش نمی‌شود.
- در این فاز فقط پیام‌های متنی `/start`، `/help` و `/status` در گفتگوهای allowlist‌شده پاسخ می‌گیرند. متن آزاد، رسانه و ارسال به EL_AI/Hub از مسیر Business هنوز فعال نیست.
- شناسهٔ اتصال Business در D1 به‌صورت hash ذخیره می‌شود. Migration `0006_business_connections.sql` باید فقط در D1 توسعه، پس از بررسی و با برنامهٔ بازگشت اجرا شود.


بررسی اولیهٔ حریم خصوصی و مرزهای مجوزدهی در [docs/PRIVACY_REVIEW_GATES.md](docs/PRIVACY_REVIEW_GATES.md) ثبت شده است. این سند هیچ قابلیتی را حذف یا غیرفعال نمی‌کند؛ Issue شمارهٔ ۱ تا تکمیل بازبینی و پذیرش باقی می‌ماند.

## تنظیمات اتصال EL_AI

مصرف‌کنندهٔ اصلی Bridge در مخزن `MR_SIAVASH_EL_AI` قرار دارد. در محیط EL_AI، این مقادیر اصلی هستند:

```dotenv
TELEGRAM_TRANSPORT=cloudflare_bridge
TELEGRAM_BRIDGE_URL=https://YOUR_DEV_WORKER_HOST
TELEGRAM_BRIDGE_SHARED_SECRET=<same-secret-as-worker>
TELEGRAM_OWNER_IDS=<numeric-owner-id>
HUB_INTEGRATION_ENABLED=true
HUB_API_BASE_URL=http://127.0.0.1:8000
```

برای `cloudflare_bridge`، EL_AI به owner ID و Hub integration فعال نیاز دارد؛ Telegram bot token در Worker می‌ماند. Hub راه‌دور فقط با HTTPS و opt-in صریح `HUB_ALLOW_REMOTE=true` مجاز است.

## CI

GitHub Actions شامل این بررسی‌هاست:

- تست‌های Python روی 3.11 و 3.12، compile و Ruff
- تست‌های Worker روی Node.js 22
- ممیزی آسیب‌پذیری dependencyهای Python
- ممیزی امنیت workflowها
- آزمون مهاجرت D1 با SQLite برای حفظ داده و محدودیت stateها

## محدودیت عملیاتی

CI و تست‌های شبیه‌سازی‌شده، صحت کد و قرارداد را بررسی می‌کنند؛ اما جایگزین smoke test واقعی نیستند. تا وقتی D1 Migrationها، Secrets، Telegram webhook، pairing، مجوزهای Hub و round-trip واقعی در محیط کنترل‌شده تأیید نشده‌اند، این شاخه یا Worker را production-ready تلقی نکن.

در این تغییرات هیچ Secret، Cloudflare production config، D1 زنده، Telegram webhook واقعی یا deployment تولیدی تغییر داده نشده است.