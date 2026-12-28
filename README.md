# MR_SIAVASH_EL_IR_BOT

> [!IMPORTANT]
> **Current repository role (2026-11-29): supporting compatibility and adapters only.** `MR_SIAVASH_EL_AI` is the sole canonical Telegram runtime and owns Telegram update intake (polling/webhook), identity, command routing, conversations, and user-facing delivery. This repository is **not an independent production Telegram bot** and must not introduce a second polling/webhook consumer for the same bot token.
>
> The machine-readable source of truth is [`capability-contract.json`](capability-contract.json); the accepted scope and work sequence are in [`docs/SUPPORTING_REPOSITORY_SCOPE_2026-11-29.md`](docs/SUPPORTING_REPOSITORY_SCOPE_2026-11-29.md). The Cloudflare Worker/D1/Bridge material below is retained as historical compatibility/reference material for isolated development, migration, and parity testing. It is not the current production target architecture. Do not use this repository to change live webhooks, production D1, Cloudflare resources, secrets, or external side effects.

## Current ownership boundaries

- **EL_AI:** canonical Telegram runtime, bot lifecycle, Telegram identity, update intake, commands, conversations, and delivery.
- **HUB:** authoritative private memory, durable tasks, tool policy, approvals, scoped integration APIs, and audit.
- **This repository:** compatibility adapters, independently tested reusable components, legacy behavior fixtures, migration/parity tests, typed contracts, and safe import/export tooling.
- **EL_AGENT and MR_SIAVASH_AI:** retain their separate device-execution and public digital-platform responsibilities; neither becomes a second Telegram runtime.

## Capability compatibility

Canonical runtime repository: `MRSIAVASSHIRBOT/MR_SIAVASH_EL_AI`.

The canonical catalogue is maintained in EL_AI. The current manifest records 58 requested items, 56 canonical implementations, and two aliases; aliases are not additional implementations. Keep adapter parity tied to the versioned catalogue rather than copying Telegram runtime or ownership logic into this repository.

The reusable Telegram Inline Query payload is documented in [contracts/telegram-inline/v1/inline-query.schema.json](contracts/telegram-inline/v1/inline-query.schema.json) and normalized by [telegram_inline_contract.py](telegram_inline_contract.py). This is a compatibility contract only; EL_AI remains responsible for answering live inline queries.

این مخزن، لایهٔ پشتیبان سازگاری و آداپتورهای قابلیت‌های تلگرام است؛ اجرای اصلی ربات و چرخهٔ عمر Telegram در `MR_SIAVASH_EL_AI` قرار دارد. جزئیات Worker/D1/Bridge در ادامه صرفاً سابقه و مرجع فنی برای توسعهٔ ایزوله و مهاجرت هستند.

## Historical Worker/Bridge implementation (reference only)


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
python -m compileall -q MR_SIAVASH_EL_IR_BOT.py self_core.py ai_router.py bot.py bot_server.py bridge.py adapters scripts tests
python -m unittest discover -s tests -v
```

برای پیکربندی مستقل Cloudflare توسعه، `cloudflare/wrangler.dev.jsonc.example` را به `cloudflare/wrangler.dev.jsonc` کپی کن، شناسهٔ D1 توسعه و hostname را جایگزین کن و Secretها را فقط با Wrangler Secret Store اضافه کن. فایل محلی در `.gitignore` قرار دارد.

راهنمای Migrationهای D1، تنظیم Worker، متغیرهای EL_AI، health/readiness، پایش و acceptance checklist در [`cloudflare/README.md`](cloudflare/README.md) است.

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

## Local capability adapters

The `adapters` package contains bounded local text, calculation, unit, QR, image, document, archive, Excel, OCR, voice, TTS, Business-normalization and media-reference adapters. It also exposes a scoped registry and a local AES-256-GCM encrypted artifact store for isolated development.

AI provider routing is hardened for per-chat overrides, per-request generation settings, validated endpoints and OS-backed credentials. Provider JSON files/exports do not contain API key values; legacy plaintext keys are scrubbed and must be configured again through the environment or trusted Keyring.

These are supporting adapters, not a second Telegram runtime. Service-backed AI/audio calls require explicit scopes and consent. Private-media storage in this branch is a local acceptance backend; production object storage and the canonical EL_AI consumer still require separate implementation and testing.

Documentation:
- [Toolkit capability guide](docs/TOOLKIT_ADAPTERS.md)
- [Canonical EL_AI consumer integration guide](docs/EL_AI_ADAPTER_INTEGRATION.md)
- [Capability parity matrix](docs/ADAPTER_PARITY_MATRIX_2026-12-28.md)

Local checks:

```bash
python -m pip install -r requirements.txt ruff
python -m compileall -q MR_SIAVASH_EL_IR_BOT.py self_core.py ai_router.py bot.py bot_server.py bridge.py adapters scripts tests
python -m ruff check adapters ai_router.py bot.py bridge.py scripts tests
python -m unittest discover -s tests -v
npm run test:worker
docker build --tag mr-siavash-el-ir-bot:local .
```

The Docker build check does not start the historical bot entrypoint. In CI, a separate smoke test confirms Tesseract English/Persian language data and Python OCR/PDF/XLSX imports inside the built image.
 
## Adapter capabilities and parity status

The reusable local adapters are documented in [docs/TOOLKIT_ADAPTERS.md](docs/TOOLKIT_ADAPTERS.md). The current implementation-versus-integration checklist is in [docs/ADAPTER_PARITY_MATRIX_2026-12-28.md](docs/ADAPTER_PARITY_MATRIX_2026-12-28.md).

The package now includes bounded text/document/archive/image utilities, local OCR and sticker conversion, opt-in speech adapters, AI provider routing with OS-backed credentials, and versioned Telegram Business/media-reference contracts. These are adapters and contracts, not a second Telegram runtime. Business replies and media ingestion still require implementation and end-to-end testing in the canonical `MR_SIAVASH_EL_AI` runtime and its private artifact service.

