

import ast
import asyncio
import hashlib
import logging
import math
import os
import random
import re
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime

logger = logging.getLogger("self")

try:
    from telethon import TelegramClient, errors, events, functions
    from telethon.sessions import StringSession
    from telethon.tl.functions.account import UpdateProfileRequest, UpdateStatusRequest
    from telethon.tl.functions.users import GetFullUserRequest
    TELETHON_AVAILABLE = True
except ImportError:
    TELETHON_AVAILABLE = False
    TelegramClient = events = functions = errors = None
    StringSession = None
    UpdateProfileRequest = UpdateStatusRequest = GetFullUserRequest = None


class SessionCredentialStore:
    """Store Telethon user sessions in the trusted OS credential manager only."""

    SERVICE_NAME = "MR_SIAVASH_EL_IR_BOT"
    TRUSTED_OS_BACKENDS = frozenset({
        "keyring.backends.macOS.Keyring",
        "keyring.backends.SecretService.Keyring",
        "keyring.backends.kwallet.DBusKeyring",
        "keyring.backends.Windows.WinVaultKeyring",
    })

    def __init__(self, api_id, keyring_api=None):
        self.account = f"telethon-user-session:{int(api_id or 0)}"
        self._keyring_api = keyring_api

    def _api(self):
        if self._keyring_api is not None:
            api = self._keyring_api
        else:
            try:
                import keyring as api
            except ImportError as exc:
                raise RuntimeError("The keyring package is required for secure Telegram session storage.") from exc
        try:
            backend = api.get_keyring()
            backend_type = (
                f"{type(backend).__module__}.{type(backend).__qualname__}"
            )
            try:
                priority = float(getattr(backend, "priority", 0))
            except (TypeError, ValueError):
                priority = 0.0
            if (
                backend_type not in self.TRUSTED_OS_BACKENDS
                or not math.isfinite(priority)
                or priority < 1.0
            ):
                raise RuntimeError(
                    "No trusted OS credential store is available; "
                    "refusing untrusted or plaintext keyring backends."
                )
        except RuntimeError:
            raise
        except Exception as exc:
            raise RuntimeError("The OS credential store is unavailable.") from exc
        return api

    def get(self):
        api = self._api()
        try:
            return api.get_password(self.SERVICE_NAME, self.account) or ""
        except Exception as exc:
            raise RuntimeError("Could not read the Telegram session from the OS credential store.") from exc

    def set(self, session_string):
        if not isinstance(session_string, str) or not session_string or len(session_string) > 16384:
            raise ValueError("The Telegram session value is invalid.")
        api = self._api()
        try:
            api.set_password(self.SERVICE_NAME, self.account, session_string)
            if api.get_password(self.SERVICE_NAME, self.account) != session_string:
                raise RuntimeError("The OS credential store did not confirm the saved session.")
        except Exception as exc:
            raise RuntimeError("Could not securely store the Telegram session in the OS credential store.") from exc


@dataclass
class SelfConfig:
    api_id: int = 0
    api_hash: str = ""
    session_string: str = ""
    phone: str = ""
    db_path: str = "data/self.db"
    admin_ids: list = field(default_factory=list)
    owner_name: str = "Siavash"
    max_sends_per_min: int = 18
    min_delay: float = 0.9
    max_delay: float = 2.6
    flood_cap_seconds: int = 900
    enemy_insult_limit_per_hour: int = 6
    shield_auto_block: bool = True


class FloodGate:
    def __init__(self, per_min=18, cap_seconds=900):
        self.per_min = per_min
        self.cap = cap_seconds
        self.tokens = float(per_min)
        self.last = time.monotonic()
        self.tripped_until = 0.0
        self.lock = asyncio.Lock()

    async def acquire(self, cost=1.0):
        async with self.lock:
            now = time.monotonic()
            if now < self.tripped_until:
                await asyncio.sleep(self.tripped_until - now)
                now = time.monotonic()
            elapsed = now - self.last
            self.last = now
            self.tokens = min(self.per_min, self.tokens + elapsed * (self.per_min / 60.0))
            if self.tokens < cost:
                need = (cost - self.tokens) * (60.0 / self.per_min)
                await asyncio.sleep(need)
                self.tokens = 0
                self.last = time.monotonic()
            else:
                self.tokens -= cost

    def trip(self, seconds):
        self.tripped_until = max(self.tripped_until, time.monotonic() + min(seconds, self.cap))


SCHEMA = """
CREATE TABLE IF NOT EXISTS self_config (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS self_rules (id INTEGER PRIMARY KEY AUTOINCREMENT, pattern TEXT, match_type TEXT DEFAULT 'contains', reply TEXT, priority INTEGER DEFAULT 5, cooldown INTEGER DEFAULT 30, enabled INTEGER DEFAULT 1, hits INTEGER DEFAULT 0, created_at TEXT);
CREATE TABLE IF NOT EXISTS self_enemies (user_id INTEGER PRIMARY KEY, username TEXT, first_name TEXT, reason TEXT, blocked INTEGER DEFAULT 0, added_at TEXT);
CREATE TABLE IF NOT EXISTS self_mutes (user_id INTEGER PRIMARY KEY, username TEXT, first_name TEXT, added_at TEXT);
CREATE TABLE IF NOT EXISTS self_saved_chats (chat_id INTEGER PRIMARY KEY, title TEXT, enabled INTEGER DEFAULT 1, added_at TEXT);
CREATE TABLE IF NOT EXISTS self_schedules (id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER, text TEXT, run_at TEXT, repeat TEXT DEFAULT 'none', enabled INTEGER DEFAULT 1, created_at TEXT);
"""


class SelfDB:
    def __init__(self, path):
        self.path = path
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.lock = threading.Lock()
        with self._conn() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(SCHEMA)

    def _conn(self):
        c = sqlite3.connect(self.path, timeout=10)
        c.row_factory = sqlite3.Row
        return c

    def x(self, q, p=()):
        with self.lock, self._conn() as c:
            cur = c.execute(q, p)
            c.commit()
            return cur.lastrowid

    def all(self, q, p=()):
        with self.lock, self._conn() as c:
            return c.execute(q, p).fetchall()

    def one(self, q, p=()):
        with self.lock, self._conn() as c:
            return c.execute(q, p).fetchone()

    def get(self, k, default=None):
        r = self.one("SELECT value FROM self_config WHERE key=?", (k,))
        return r["value"] if r else default

    def set(self, k, v):
        if k == "session_string":
            raise ValueError("Telegram user sessions must be stored in the OS credential store, not SQLite.")
        self.x("REPLACE INTO self_config (key, value) VALUES (?,?)", (k, str(v)))

    def flag(self, k, default=False):
        v = self.get(k)
        return default if v is None else v == "1"

    def set_flag(self, k, on):
        self.set(k, "1" if on else "0")


class RuleEngine:
    def __init__(self, db):
        self.db = db
        self.cooldowns = {}

    def add(self, pattern, reply, match_type="contains", priority=5, cooldown=30):
        return self.db.x("INSERT INTO self_rules (pattern, match_type, reply, priority, cooldown, created_at) VALUES (?,?,?,?,?,?)",
                         (pattern, match_type, reply, int(priority), int(cooldown), datetime.now().isoformat()))

    def delete(self, rid):
        self.db.x("DELETE FROM self_rules WHERE id=?", (int(rid),))

    def list(self, limit=50):
        return self.db.all("SELECT * FROM self_rules ORDER BY priority DESC, id ASC LIMIT ?", (limit,))

    def match(self, text, user_id):
        if not text:
            return None
        low = text.lower()
        now = time.time()
        for r in self.db.all("SELECT * FROM self_rules WHERE enabled=1 ORDER BY priority DESC, id ASC"):
            key = (r["id"], user_id)
            if now - self.cooldowns.get(key, 0) < (r["cooldown"] or 0):
                continue
            hit = False
            try:
                if r["match_type"] == "exact":
                    hit = low.strip() == r["pattern"].lower().strip()
                elif r["match_type"] == "regex":
                    hit = re.search(r["pattern"], text, re.IGNORECASE) is not None
                elif r["match_type"] == "startswith":
                    hit = low.startswith(r["pattern"].lower())
                else:
                    hit = r["pattern"].lower() in low
            except re.error:
                hit = False
            if hit:
                self.cooldowns[key] = now
                self.db.x("UPDATE self_rules SET hits = hits + 1 WHERE id=?", (r["id"],))
                return r
        return None


JOKES = [
    "به یه نفر گفتن برو یه چیزی بیار که هم بخندی هم گریه کنی… رفت پیاز آورد ✨",
    "میگن پول خوشبختی نمیاره، من با پول حاضرم امتحانش کنم ✨",
    "دیشب خواب دیدم پولدار شدم، از خواب پریدم، باز خوابیدم ادامه بدم ✨",
]
FORTUNES = [
    "فال تو: صبر کن، چیزی که می‌خوای نزدیک‌ست ✨",
    "فال تو: خبر خوب در راهه، از جایی که انتظارشو نداری ✨",
    "فال تو: وقت شروع یه کار تازه‌ست ✨",
]
AFK_DEFAULT = "الان نیستم، بعداً جواب می‌دم ✨"


def _h(a, b):
    return int(hashlib.sha256(f"{a}:{b}".encode()).hexdigest(), 16)


def love_percent(a, b):
    return _h(min(str(a), str(b)), max(str(a), str(b))) % 101


def safe_calc(expr):
    allowed = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Num, ast.Constant,
               ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.Mod,
               ast.USub, ast.UAdd, ast.FloorDiv)
    try:
        tree = ast.parse(expr, mode="eval")
        for n in ast.walk(tree):
            if not isinstance(n, allowed):
                return "❌ فقط عملگر ریاضی"
        return str(eval(compile(tree, "<calc>", "eval"), {"__builtins__": {}}, {}))
    except (ArithmeticError, SyntaxError, ValueError, TypeError, OverflowError):
        return "❌ نامعتبر"


class SelfEngine:
    def __init__(self, cfg: SelfConfig, bot=None, ai_fn=None, session_store=None):
        self.cfg = cfg
        self.bot = bot
        self.ai_fn = ai_fn
        self.session_store = session_store or SessionCredentialStore(cfg.api_id)
        if cfg.session_string:
            self.session_store.set(cfg.session_string)
        self.db = SelfDB(cfg.db_path)
        self.rules = RuleEngine(self.db)
        self.gate = FloodGate(cfg.max_sends_per_min, cfg.flood_cap_seconds)
        self.client = None
        self.loop = None
        self.thread = None
        self.ready = False
        self.me = None
        self.pending_input = {}
        self.insult_log = {}
        self._stop = threading.Event()
        self._stats = {"received": 0, "replied": 0, "blocked": 0, "errors": 0}

    def status(self):
        return {
            "available": TELETHON_AVAILABLE,
            "ready": self.ready,
            "enabled": self.db.flag("enabled", True),
            "me": getattr(self.me, "username", None),
            "has_session": bool(self.cfg.session_string),
            "stats": dict(self._stats),
            "rules": len(self.db.all("SELECT id FROM self_rules")),
            "enemies": len(self.db.all("SELECT user_id FROM self_enemies")),
            "mutes": len(self.db.all("SELECT user_id FROM self_mutes")),
        }

    def start(self):
        if not TELETHON_AVAILABLE:
            return False
        if self.thread and self.thread.is_alive():
            return True
        self.thread = threading.Thread(target=self._run_loop, daemon=True)
        self.thread.start()
        return True

    def _run_loop(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_until_complete(self._boot())
            self.loop.run_forever()
        except Exception as exc:  # noqa: BLE001 - isolate unexpected event-loop failures.
            logger.error("Self-Bot event loop failed: %s", type(exc).__name__)

    async def _boot(self):
        if not self.cfg.session_string:
            return
        try:
            await self._connect(self.cfg.session_string)
        except Exception as exc:  # noqa: BLE001 - startup depends on version-specific Telethon/network errors.
            logger.error("Self-Bot startup failed: %s", type(exc).__name__)

    async def _connect(self, session_string):
        self.client = TelegramClient(StringSession(session_string), self.cfg.api_id, self.cfg.api_hash,
                                     flood_sleep_threshold=60, device_model="MR-SIAVASH-SELF")
        await self.client.connect()
        if not await self.client.is_user_authorized():
            raise RuntimeError("unauthorized")
        self.me = await self.client.get_me()
        session_string = self.client.session.save()
        self.session_store.set(session_string)
        self.cfg.session_string = session_string
        self.client.add_event_handler(self.on_incoming, events.NewMessage(incoming=True))
        self.ready = True
        logger.info(f"self ready @{getattr(self.me, 'username', self.me.id)}")

    async def login(self, phone, admin_id):
        if not TELETHON_AVAILABLE:
            return "❌ telethon نصب نیست", False
        try:
            if self.client and self.client.is_connected():
                await self.client.disconnect()
        except Exception as exc:  # noqa: BLE001 - a stale connection must not block a fresh login attempt.
            logger.warning("Previous Telethon connection cleanup failed: %s", type(exc).__name__)
        client = TelegramClient(StringSession(""), self.cfg.api_id, self.cfg.api_hash, flood_sleep_threshold=60)
        try:
            await client.connect()
            sent = await client.send_code_request(phone)
            code = await self._ask_admin(admin_id, "📲 کد ورود:")
            if not code:
                return "❌ کد دریافت نشد", False
            try:
                await client.sign_in(phone=phone, code=code.strip(), phone_code_hash=sent.phone_code_hash)
            except errors.SessionPasswordNeededError:
                pwd = await self._ask_admin(admin_id, "🔐 رمز 2FA:")
                await client.sign_in(password=pwd.strip())
            self.client = client
            self.me = await client.get_me()
            session_string = client.session.save()
            self.session_store.set(session_string)
            self.cfg.session_string = session_string
            client.add_event_handler(self.on_incoming, events.NewMessage(incoming=True))
            self.ready = True
            return f"✅ فعال — @{getattr(self.me, 'username', self.me.id)}", True
        except errors.PhoneCodeInvalidError:
            return "❌ کد اشتباه", False
        except Exception as exc:  # noqa: BLE001 - login errors vary across Telegram/Telethon versions.
            logger.warning("Telethon login failed: %s", type(exc).__name__)
            return "❌ ورود انجام نشد؛ وضعیت اتصال و گزارش محلی را بررسی کن.", False

    async def _ask_admin(self, admin_id, prompt, timeout=180):
        fut = self.loop.create_future()
        self.pending_input[admin_id] = fut
        try:
            if self.bot:
                self.bot.send_message(admin_id, prompt)
            return await asyncio.wait_for(fut, timeout=timeout)
        except TimeoutError:
            return None
        finally:
            self.pending_input.pop(admin_id, None)

    def feed_input(self, admin_id, text):
        fut = self.pending_input.get(admin_id)
        if not fut or not self.loop:
            return False
        self.loop.call_soon_threadsafe(lambda: (not fut.done()) and fut.set_result(text))
        return True

    def submit(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self.loop) if self.loop else None

    async def _send(self, peer, text, reply_to=None):
        if not self.client:
            return None
        await self.gate.acquire()
        await asyncio.sleep(random.uniform(self.cfg.min_delay, self.cfg.max_delay))
        try:
            return await self.client.send_message(peer, text, reply_to=reply_to, parse_mode="md")
        except errors.FloodWaitError as e:
            self.gate.trip(e.seconds)
            return None
        except Exception as exc:  # noqa: BLE001 - keep one failed Telegram send from terminating the loop.
            self._stats["errors"] += 1
            logger.warning("Self-Bot send failed: %s", type(exc).__name__)
            return None

    async def on_incoming(self, event):
        try:
            if not self.db.flag("enabled", True):
                return
            sender = await event.get_sender()
            if not sender or not hasattr(sender, "id"):
                return
            sid = sender.id
            if self.me and sid == self.me.id:
                return
            self._stats["received"] += 1
            text = event.raw_text or ""

            if (
                self.db.one("SELECT 1 FROM self_enemies WHERE user_id=?", (sid,))
                and self.db.flag("shield", True)
            ):
                    self._stats["blocked"] += 1
                    if event.is_private:
                        try:
                            await self.client.block_user(sid)
                        except Exception as exc:  # noqa: BLE001 - Telegram moderation actions may be unavailable.
                            logger.warning("Self-Bot moderation action failed: %s", type(exc).__name__)
                    elif event.is_group:
                        try:
                            await event.delete()
                        except Exception as exc:  # noqa: BLE001 - Telegram moderation actions may be unavailable.
                            logger.warning("Self-Bot moderation action failed: %s", type(exc).__name__)
                    return

            if self.db.one("SELECT 1 FROM self_mutes WHERE user_id=?", (sid,)):
                try:
                    await event.delete()
                except Exception as exc:  # noqa: BLE001 - deletion may be unavailable for this chat/message.
                    logger.warning("Self-Bot mute cleanup failed: %s", type(exc).__name__)
                return

            afk = self.db.get("afk")
            if afk and event.is_private:
                await self._send(event.chat_id, afk, reply_to=event.id)
                return

            rule = self.rules.match(text, sid)
            if rule:
                await self._send(event.chat_id, rule["reply"], reply_to=event.id)
                self._stats["replied"] += 1
                return

            if self.db.flag("ai_fallback", True) and event.is_private and self.ai_fn and text.strip():
                try:
                    ans = await self.ai_fn(text.strip())
                    if ans:
                        await self._send(event.chat_id, ans, reply_to=event.id)
                        self._stats["replied"] += 1
                except Exception as exc:  # noqa: BLE001 - keep AI provider failures local to this update.
                    logger.warning("Self-Bot AI reply failed: %s", type(exc).__name__)
        except Exception as exc:  # noqa: BLE001 - isolate malformed updates and Telethon event failures.
            self._stats["errors"] += 1
            logger.warning("Self-Bot update failed: %s", type(exc).__name__)

    def migrate_legacy_session_to_keyring(self, confirmed=False):
        """Move an old SQLite session only after an explicit caller confirmation."""
        if not confirmed:
            raise ValueError("Explicit confirmation is required before migrating the legacy SQLite session.")
        row = self.db.one("SELECT value FROM self_config WHERE key='session_string'")
        if not row or not row["value"]:
            return False
        legacy_session = str(row["value"])
        self.session_store.set(legacy_session)
        if self.session_store.get() != legacy_session:
            raise RuntimeError("The OS credential store did not verify the migrated session.")
        self.db.x("DELETE FROM self_config WHERE key='session_string'")
        self.cfg.session_string = legacy_session
        return True

    def panel_send(self, chat_id, text):
        if not self.loop:
            return None
        return asyncio.run_coroutine_threadsafe(self._send(chat_id, text), self.loop)

    def panel_sessions(self, chat_id):
        async def _go():
            try:
                res = await self.client(functions.account.GetAuthorizationsRequest())
                out = "🔐 **نشست‌ها:**\n"
                for a in res.authorizations[:15]:
                    out += f"• {a.device_model} | {a.platform} | {a.country} | {a.ip}\n"
                await self._send(chat_id, out[:3500])
            except Exception as exc:  # noqa: BLE001 - hide sensitive session metadata and API details.
                logger.warning("Telegram session listing failed: %s", type(exc).__name__)
                await self._send(chat_id, "❌ خواندن نشست‌ها انجام نشد.")
        return self.submit(_go())


_ENGINE = None


def build_engine(api_id, api_hash, session_string, db_path, admin_ids, owner_name, bot=None, ai_fn=None):
    global _ENGINE
    cfg = SelfConfig(
        api_id=int(api_id or 0), api_hash=api_hash or "",
        session_string="", db_path=db_path,
        admin_ids=admin_ids or [], owner_name=owner_name)
    store = SessionCredentialStore(cfg.api_id)
    try:
        if session_string:
            store.set(str(session_string))
        cfg.session_string = store.get()
    except Exception as exc:  # noqa: BLE001 - OS credential backends have platform-specific failures.
        # Fail closed: never fall back to a plaintext session value in SQLite or config.
        logger.error("Secure Telegram session storage unavailable: %s", type(exc).__name__)
        cfg.session_string = ""
    _ENGINE = SelfEngine(cfg, bot=bot, ai_fn=ai_fn, session_store=store)
    if _ENGINE.db.one("SELECT 1 FROM self_config WHERE key='session_string'"):
        logger.warning(
            "A legacy plaintext Telegram session exists in SQLite. It was not loaded or deleted; "
            "use the explicit migration method after reviewing the credential store."
        )
    _ENGINE.start()
    return _ENGINE


def get_engine():
    return _ENGINE
