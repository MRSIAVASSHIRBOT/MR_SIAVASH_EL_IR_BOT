# -*- coding: utf-8 -*-
# MR_SIAVASH ELITE v8.0 FINAL — Fully complete. Zero stubs.

import os, sys, json, sqlite3, secrets, re, base64, requests, socket, subprocess
import time, hashlib, io, tempfile, zipfile, csv, struct, statistics, threading
import random, urllib.parse, codecs, httpx, shlex, ssl, functools, traceback
import logging, signal, string, asyncio, atexit, math, importlib
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed
from logging.handlers import RotatingFileHandler

def _try(m, a=None):
    try:
        mod = importlib.import_module(m)
        return getattr(mod, a) if a else mod
    except: return None

Image, ExifTags = _try("PIL.Image"), _try("PIL.ExifTags")
BeautifulSoup = _try("bs4", "BeautifulSoup")
np = _try("numpy")
qrcode = _try("qrcode")
jdatetime = _try("jdatetime")
PyPDF2 = _try("PyPDF2")
Document = _try("docx", "Document")
openpyxl = _try("openpyxl")
dns = _try("dns.resolver")
whois = _try("whois")
FPDF = _try("fpdf", "FPDF")
Groq = _try("groq", "Groq")
Flask = _try("flask", "Flask")
req = _try("flask", "request")
abort = _try("flask", "abort")
pyzbar = _try("pyzbar.pyzbar", "decode")

try:
    from telethon import TelegramClient, events, functions as tlfn, errors as tlerr
    from telethon.sessions import StringSession
    TELETHON_OK = True
except: TELETHON_OK = False

import telebot
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton, Update
from ai_router import AIRouter, Provider

# ═══ PATHS ═══
BASE = os.path.dirname(os.path.abspath(__file__))
os.chdir(BASE)
for d in ("data","data/library","data/breach","data/logs","data/plugins","data/backups"):
    os.makedirs(os.path.join(BASE, d), exist_ok=True)

_lh = RotatingFileHandler(os.path.join(BASE,"data","logs","bot.log"), maxBytes=5*1024*1024, backupCount=5, encoding="utf-8")
_lh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
logging.basicConfig(level=logging.INFO, handlers=[_lh, logging.StreamHandler()])
logger = logging.getLogger("elite")
for n in ("telebot","telethon","httpx","urllib3"): logging.getLogger(n).setLevel(logging.WARNING)

# ═══ CONFIG ═══
def _load_cfg():
    c = {}
    p = os.path.join(BASE, "SIA.env")
    if os.path.exists(p):
        for ln in open(p, encoding="utf-8"):
            ln = ln.strip()
            if ln and not ln.startswith("#") and "=" in ln:
                k, v = ln.split("=", 1)
                c[k.strip()] = v.strip().strip("'").strip('"')
    c.update({k: v for k, v in os.environ.items()})
    return c

CFG = _load_cfg()
def cfg(k, d=None): return CFG.get(k, d)

# Provider secrets from the local SIA.env config are exposed to the Router
# through process memory only; they are never written back to provider JSON.
for _provider_key in ("GROQ_API_KEY", "OPENROUTER_API_KEY", "TOGETHER_API_KEY", "HUGGINGFACE_API_KEY"):
    _configured_secret = CFG.get(_provider_key)
    if isinstance(_configured_secret, str) and _configured_secret:
        os.environ.setdefault(_provider_key, _configured_secret)

def cfg_int(k, d=0):
    try: return int(CFG.get(k, d))
    except: return d
def cfg_bool(k, d=False):
    v = CFG.get(k, "")
    return str(v).lower() in ("1","yes","true","on") if v else d

TOKEN = cfg("TELEGRAM_TOKEN", "")
ADMINS = [int(x) for x in cfg("ADMIN_IDS", "").split(",") if x.strip().lstrip("-").isdigit()]
OWNER = cfg("OWNER_NAME", "Siavash")
WEBHOOK_URL = cfg("WEBHOOK_URL", "").rstrip("/")
WEBHOOK_PORT = cfg_int("WEBHOOK_PORT", 8080)
WEBHOOK_SECRET = cfg("WEBHOOK_SECRET", "")
if not TOKEN: print("❌ TELEGRAM_TOKEN missing"); sys.exit(1)

# ═══ STATE ═══
START_TIME = time.time()
HTTP = requests.Session()
SHUTDOWN = threading.Event()
BOT_USERNAME = None
BOT_ID = None

if cfg_bool("USE_PROXY"):
    pt, ph, pp = cfg("PROXY_TYPE","socks5h"), cfg("PROXY_HOST","127.0.0.1"), cfg("PROXY_PORT","10808")
    if ph and pp:
        purl = f"{pt}://{ph}:{pp}"
        HTTP.proxies = {"http": purl, "https": purl}
        try:
            import telebot.apihelper as _api
            _api.proxy = {"http": purl, "https": purl}
        except: pass

# ═══ AI ═══
AI = AIRouter(config_path=os.path.join(BASE,"data","ai_providers.json"), http_session=HTTP)
AI.detect_local()

# ═══ DB ═══
DB_PATH = os.path.join(BASE,"data","bot.db")
SELF_DB = os.path.join(BASE,"data","self.db")
LIB_DIR = os.path.join(BASE,"data","library")
BREACH_DIR = os.path.join(BASE,"data","breach")
BACKUP_DIR = os.path.join(BASE,"data","backups")
_lock = threading.Lock()

def _cx(p):
    c = sqlite3.connect(p, timeout=15, check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c

def db(q, p=(), path=DB_PATH):
    with _lock:
        c = _cx(path)
        try:
            cur = c.execute(q, p); c.commit()
            return cur.lastrowid if q.strip().upper().startswith(("INSERT","REPLACE","UPDATE","DELETE")) else cur.fetchall()
        finally: c.close()

def db1(q, p=(), path=DB_PATH):
    with _lock:
        c = _cx(path)
        try: return c.execute(q, p).fetchone()
        finally: c.close()

def init_dbs():
    c = _cx(DB_PATH); c.execute("PRAGMA journal_mode=WAL")
    c.executescript("""
    CREATE TABLE IF NOT EXISTS users(chat_id INTEGER PRIMARY KEY, username TEXT, first_name TEXT, last_active TEXT);
    CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT, updated_at TEXT);
    CREATE TABLE IF NOT EXISTS msg_history(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, chat_id INTEGER, role TEXT, content TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS memory(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, kind TEXT, content TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS ai_cache(hash TEXT PRIMARY KEY, response TEXT, created_at REAL);
    CREATE TABLE IF NOT EXISTS tickets(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, username TEXT, message TEXT, status TEXT, admin_reply TEXT, created_at TEXT, replied_at TEXT);
    CREATE TABLE IF NOT EXISTS bans(user_id INTEGER PRIMARY KEY, reason TEXT, banned_at TEXT, until TEXT);
    CREATE TABLE IF NOT EXISTS faqs(id INTEGER PRIMARY KEY AUTOINCREMENT, keyword TEXT UNIQUE, answer TEXT, hits INTEGER DEFAULT 0, created_at TEXT);
    CREATE TABLE IF NOT EXISTS library(id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, content TEXT, file_type TEXT, file_path TEXT, uploaded_by INTEGER, uploaded_at TEXT, tags TEXT, likes INTEGER DEFAULT 0, views INTEGER DEFAULT 0);
    CREATE VIRTUAL TABLE IF NOT EXISTS library_fts USING fts5(title, content, tags, content=library, content_rowid=id);
    CREATE TABLE IF NOT EXISTS pentest_history(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, tool TEXT, target TEXT, results TEXT, executed_at TEXT);
    CREATE TABLE IF NOT EXISTS deepeye(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, file_name TEXT, hashes TEXT, metadata TEXT, sensitive TEXT, ai TEXT, analyzed_at TEXT);
    CREATE TABLE IF NOT EXISTS whisper(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, input_type TEXT, text_content TEXT, stylometry TEXT, profile TEXT, source TEXT, metadata TEXT, analyzed_at TEXT);
    CREATE TABLE IF NOT EXISTS rate_limits(user_id INTEGER, action TEXT, last_ts REAL, PRIMARY KEY(user_id, action));
    CREATE TABLE IF NOT EXISTS capsules(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, chat_id INTEGER, text TEXT, send_at TEXT, sent INTEGER DEFAULT 0, created_at TEXT);
    CREATE TABLE IF NOT EXISTS analytics(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, action TEXT, detail TEXT, at TEXT);
    """)
    c.execute("CREATE TRIGGER IF NOT EXISTS lib_ai AFTER INSERT ON library BEGIN INSERT INTO library_fts(rowid,title,content,tags) VALUES(new.id,new.title,new.content,new.tags); END")
    c.execute("CREATE TRIGGER IF NOT EXISTS lib_ad AFTER DELETE ON library BEGIN INSERT INTO library_fts(library_fts,rowid,title,content,tags) VALUES('delete',old.id,old.title,old.content,old.tags); END")
    c.commit(); c.close()

    c = _cx(SELF_DB); c.execute("PRAGMA journal_mode=WAL")
    c.executescript("""
    CREATE TABLE IF NOT EXISTS cfg(key TEXT PRIMARY KEY, value TEXT);
    CREATE TABLE IF NOT EXISTS rules(id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER DEFAULT 0, pattern TEXT, match_type TEXT DEFAULT 'contains', reply TEXT, priority INTEGER DEFAULT 5, cooldown INTEGER DEFAULT 30, enabled INTEGER DEFAULT 1, hits INTEGER DEFAULT 0, created_at TEXT);
    CREATE TABLE IF NOT EXISTS enemies(user_id INTEGER PRIMARY KEY, username TEXT, name TEXT, blocked INTEGER DEFAULT 0, added_at TEXT);
    CREATE TABLE IF NOT EXISTS mutes(user_id INTEGER PRIMARY KEY, username TEXT, added_at TEXT);
    CREATE TABLE IF NOT EXISTS saved_chats(chat_id INTEGER PRIMARY KEY, title TEXT, added_at TEXT);
    CREATE TABLE IF NOT EXISTS deleted_msgs(id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER, sender_id INTEGER, sender_name TEXT, text TEXT, saved_at TEXT);
    """)
    c.commit(); c.close()

init_dbs()

def db_set(k, v): db("REPLACE INTO settings(key,value,updated_at) VALUES (?,?,?)", (k, v, datetime.now().isoformat()))
def db_get(k, d=None):
    r = db1("SELECT value FROM settings WHERE key=?", (k,)); return r["value"] if r else d
def db_del(k): db("DELETE FROM settings WHERE key=?", (k,))

# ═══ AI HELPERS ═══
def ai_ask(prompt, system=None, max_tokens=512, temp=0.7, chat_id=None):
    cache_scope = f"{chat_id or 0}::{system}::{prompt}::{max_tokens}::{temp}"
    h = hashlib.sha256(cache_scope.encode()).hexdigest()
    r = db1("SELECT response,created_at FROM ai_cache WHERE hash=?", (h,))
    if r and time.time() - r["created_at"] < 300: return r["response"]
    txt, _ = AI.ask(prompt, system, chat_id=chat_id, max_tokens=max_tokens, temperature=temp)
    if not txt: return None
    db("REPLACE INTO ai_cache(hash,response,created_at) VALUES (?,?,?)", (h, txt, time.time()))
    return txt

def ai_chat(uid, cid, text, max_tokens=350):
    hist = list(reversed(db("SELECT role,content FROM msg_history WHERE user_id=? ORDER BY id DESC LIMIT 10", (uid,))))
    mem = "\n".join(f"[{r['kind']}] {r['content']}" for r in reversed(db("SELECT kind,content FROM memory WHERE user_id=? ORDER BY id DESC LIMIT 5", (uid,))))
    base = db_get("ai_system_prompt", f"تو {OWNER} هستی، فارسی کوتاه و صمیمی. نقطه نذار، ✨ بذار. آخر پیام ✨")
    sys_p = base + (f"\n\nحافظه:\n{mem}" if mem else "")
    full = ("تاریخچه:\n" + "\n".join(f"{h['role']}: {h['content']}" for h in hist) + f"\n\nپیام: {text}") if hist else text
    ans = ai_ask(full, system=sys_p, max_tokens=max_tokens, temp=0.85, chat_id=cid)
    if ans:
        db("INSERT INTO msg_history(user_id,chat_id,role,content,created_at) VALUES (?,?,?,?,?)", (uid, cid, "user", text[:4000], datetime.now().isoformat()))
        db("INSERT INTO msg_history(user_id,chat_id,role,content,created_at) VALUES (?,?,?,?,?)", (uid, cid, "assistant", ans[:4000], datetime.now().isoformat()))
        db("INSERT INTO memory(user_id,kind,content,created_at) VALUES (?,?,?,?)", (uid, "u", text[:200], datetime.now().isoformat()))
        db("INSERT INTO memory(user_id,kind,content,created_at) VALUES (?,?,?,?)", (uid, "a", ans[:200], datetime.now().isoformat()))
    return ans

def faq_match(text):
    low = (text or "").lower()
    for r in db("SELECT keyword,answer FROM faqs ORDER BY hits DESC"):
        if r["keyword"].lower() in low:
            db("UPDATE faqs SET hits=hits+1 WHERE keyword=?", (r["keyword"],))
            return r["answer"]
    return None

def transcribe_voice(file_data):
    if not Groq or not os.environ.get("GROQ_API_KEY"):
        return None
    try:
        client = Groq(api_key=os.environ.get("GROQ_API_KEY") or cfg("GROQ_API_KEY",""))
        r = client.audio.transcriptions.create(
            file=("voice.ogg", file_data),
            model="whisper-large-v3", language="fa",
        )
        return r.text
    except Exception as e:
        logger.warning(f"transcribe: {e}"); return None

# ═══ SELF ENGINE ═══
class FloodGate:
    def __init__(self, pm=18, cap=900):
        self.pm, self.cap = pm, cap
        self.tk, self.last, self.trip_until = float(pm), time.monotonic(), 0.0
        self.lock = asyncio.Lock() if TELETHON_OK else None
    async def acquire(self, cost=1.0):
        if not self.lock: return
        async with self.lock:
            now = time.monotonic()
            if now < self.trip_until:
                await asyncio.sleep(self.trip_until - now); now = time.monotonic()
            self.tk = min(self.pm, self.tk + (now - self.last) * (self.pm / 60.0)); self.last = now
            if self.tk < cost:
                await asyncio.sleep((cost - self.tk) * (60.0 / self.pm)); self.tk = 0; self.last = time.monotonic()
            else: self.tk -= cost
    def trip(self, s): self.trip_until = max(self.trip_until, time.monotonic() + min(s, self.cap))

def self_k(k, d=None):
    r = db1("SELECT value FROM cfg WHERE key=?", (k,), path=SELF_DB); return r["value"] if r else d
def self_set(k, v): db("REPLACE INTO cfg(key,value) VALUES (?,?)", (k, str(v)), path=SELF_DB)

class SelfEngine:
    def __init__(self):
        self.client, self.loop, self.ready, self.me = None, None, False, None
        self.gate = FloodGate(); self.pending = {}
        self.stats = {"recv":0,"repl":0,"err":0,"blocked":0,"deleted":0}
        if TELETHON_OK: threading.Thread(target=self._run, daemon=True).start()
    def _run(self):
        self.loop = asyncio.new_event_loop(); asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_until_complete(self._boot()); self.loop.run_forever()
        except Exception as e: logger.error(f"self: {e}")
    async def _boot(self):
        sess = self_k("session")
        if not sess: return
        aid, ah = cfg("SELF_API_ID",""), cfg("SELF_API_HASH","")
        if not aid or not ah: return
        try:
            self.client = TelegramClient(StringSession(sess), int(aid), ah, flood_sleep_threshold=60, device_model="ELITE")
            await self.client.connect()
            if not await self.client.is_user_authorized(): raise RuntimeError("unauth")
            self.me = await self.client.get_me()
            self_set("session", self.client.session.save())
            self.client.add_event_handler(self._on_new, events.NewMessage(incoming=True))
            self.ready = True
            logger.info(f"🧿 self @{getattr(self.me,'username',self.me.id)}")
        except Exception as e: logger.error(f"self boot: {e}")
    async def login(self, phone, aid):
        api_id, api_hash = cfg("SELF_API_ID",""), cfg("SELF_API_HASH","")
        if not api_id or not api_hash: return "❌ SELF_API_ID/HASH تنظیم نشده", False
        try:
            if self.client and self.client.is_connected(): await self.client.disconnect()
        except: pass
        cl = TelegramClient(StringSession(""), int(api_id), api_hash, flood_sleep_threshold=60)
        try:
            await cl.connect()
            sent = await cl.send_code_request(phone)
            code = await self._ask(aid, "📲 کد ورود:")
            if not code: return "❌ کد دریافت نشد", False
            try: await cl.sign_in(phone=phone, code=code.strip(), phone_code_hash=sent.phone_code_hash)
            except tlerr.SessionPasswordNeededError:
                pwd = await self._ask(aid, "🔐 رمز 2FA:")
                await cl.sign_in(password=(pwd or "").strip())
            self.client, self.me = cl, await cl.get_me()
            self_set("session", cl.session.save())
            cl.add_event_handler(self._on_new, events.NewMessage(incoming=True))
            self.ready = True
            return f"✅ @{getattr(self.me,'username',self.me.id)}", True
        except tlerr.PhoneCodeInvalidError: return "❌ کد اشتباه", False
        except tlerr.FloodWaitError as e: return f"⏳ {e.seconds}s", False
        except Exception as e: return f"❌ {e}", False
    async def _ask(self, aid, prompt, timeout=180):
        fut = self.loop.create_future(); self.pending[aid] = fut
        try:
            bot.send_message(aid, prompt); return await asyncio.wait_for(fut, timeout=timeout)
        except asyncio.TimeoutError: return None
        finally: self.pending.pop(aid, None)
    def feed(self, aid, text):
        fut = self.pending.get(aid)
        if not fut or not self.loop: return False
        self.loop.call_soon_threadsafe(lambda: (not fut.done()) and fut.set_result(text)); return True
    def submit(self, coro): return asyncio.run_coroutine_threadsafe(coro, self.loop) if self.loop else None
    async def _send(self, peer, text, reply=None):
        if not self.client: return
        await self.gate.acquire()
        try:
            async with self.client.action(peer, "typing"): await asyncio.sleep(min(2.0, max(0.4, len(text)/55)))
            await self.client.send_message(peer, text, reply_to=reply, parse_mode="md")
        except tlerr.FloodWaitError as e: self.gate.trip(e.seconds); self.stats["err"] += 1
        except: self.stats["err"] += 1
    async def _on_new(self, event):
        try:
            if self_k("enabled","1") != "1": return
            sender = await event.get_sender()
            if not sender or not hasattr(sender,"id") or (self.me and sender.id == self.me.id): return
            self.stats["recv"] += 1; text = event.raw_text or ""
            if db1("SELECT 1 FROM enemies WHERE user_id=?", (sender.id,), path=SELF_DB):
                if self_k("shield","1") == "1":
                    self.stats["blocked"] += 1
                    if event.is_private:
                        try: await self.client.block_user(sender.id)
                        except: pass
                    elif event.is_group:
                        try: await event.delete()
                        except: pass
                return
            if db1("SELECT 1 FROM mutes WHERE user_id=?", (sender.id,), path=SELF_DB):
                try: await event.delete()
                except: pass
                return
            afk = self_k("afk")
            if afk and event.is_private: await self._send(event.chat_id, afk, event.id); return
            for r in db("SELECT * FROM rules WHERE enabled=1 AND (chat_id=0 OR chat_id=?) ORDER BY priority DESC", (event.chat_id,), path=SELF_DB):
                hit = False
                try:
                    if r["match_type"] == "exact": hit = text.lower().strip() == r["pattern"].lower().strip()
                    elif r["match_type"] == "regex": hit = re.search(r["pattern"], text, re.I) is not None
                    elif r["match_type"] == "startswith": hit = text.lower().startswith(r["pattern"].lower())
                    else: hit = r["pattern"].lower() in text.lower()
                except: pass
                if hit:
                    await self._send(event.chat_id, r["reply"], event.id)
                    db("UPDATE rules SET hits=hits+1 WHERE id=?", (r["id"],), path=SELF_DB)
                    self.stats["repl"] += 1; return
            if self_k("ai_fallback","1") == "1" and event.is_private and text.strip():
                ck = f"ai_cd:{sender.id}"
                if time.time() - float(self_k(ck, "0") or 0) > 25:
                    self_set(ck, time.time())
                    try:
                        ans = ai_chat(sender.id, event.chat_id, text, 180)
                        if ans: await self._send(event.chat_id, ans, event.id); self.stats["repl"] += 1
                    except: pass
        except Exception as e: logger.error(f"on_new: {e}")
    def status(self):
        return {"ready": self.ready, "enabled": self_k("enabled","1")=="1",
                "me": getattr(self.me,"username",None) if self.me else None,
                "has_session": bool(self_k("session")),
                "stats": dict(self.stats),
                "rules": len(db("SELECT id FROM rules", path=SELF_DB)),
                "enemies": len(db("SELECT user_id FROM enemies", path=SELF_DB)),
                "mutes": len(db("SELECT user_id FROM mutes", path=SELF_DB))}
    def panel_sessions(self, chat_id):
        async def _go():
            try:
                res = await self.client(tlfn.account.GetAuthorizationsRequest())
                out = "🔐 **نشست‌های فعال:**\n\n"
                for a in res.authorizations[:10]: out += f"• {a.device_model} | {a.platform} | {a.country} | {a.ip}\n"
                await self._send(chat_id, out[:3500])
            except Exception as e: await self._send(chat_id, f"❌ {e}")
        return self.submit(_go())

SELF = SelfEngine()

# ═══ BOT ═══
bot = telebot.TeleBot(TOKEN, parse_mode=None)
try:
    _me = bot.get_me(); BOT_USERNAME, BOT_ID = _me.username, _me.id
except: pass

BIZ = {}

def biz_on(): return db_get("business_enabled","1") == "1"
def biz_send(bc_id, cid, text, rid=None):
    try: bot.api.send_message(chat_id=cid, text=text, business_connection_id=bc_id, reply_to_message_id=rid, allow_sending_without_reply=True)
    except Exception as e: logger.warning(f"biz: {e}")
def biz_conn(bc):
    try: BIZ[bc.id] = {"uid": bc.user.id, "un": bc.user.username, "on": getattr(bc, "is_enabled", True)}
    except: pass
def biz_msg(m):
    if not biz_on(): return
    bc = getattr(m, "business_connection_id", None)
    if not bc or not m.text or banned(m.from_user.id): return
    faq = faq_match(m.text)
    if faq: biz_send(bc, m.chat.id, faq, m.message_id); return
    away = db_get("away")
    if away: biz_send(bc, m.chat.id, away, m.message_id); return
    ans = ai_chat(m.from_user.id, m.chat.id, m.text, 200)
    if ans: biz_send(bc, m.chat.id, ans, m.message_id)

_orig_p = bot.process_new_updates
def _patched(updates):
    reg = []
    for u in updates:
        try:
            bc = getattr(u, "business_connection", None)
            if bc: biz_conn(bc); continue
            bm = getattr(u, "business_message", None)
            if bm: biz_msg(bm); continue
            reg.append(u)
        except Exception as e: logger.warning(f"biz intercept: {e}"); reg.append(u)
    if reg: _orig_p(reg)
bot.process_new_updates = _patched

# ═══ UTILS ═══
def reg(m): db("REPLACE INTO users(chat_id,username,first_name,last_active) VALUES (?,?,?,?)", (m.chat.id, m.from_user.username or "", m.from_user.first_name or "", datetime.now().isoformat()))
def is_admin(uid): return uid in ADMINS
def banned(uid):
    r = db1("SELECT until FROM bans WHERE user_id=?", (uid,))
    if not r: return False
    if r["until"] and r["until"] < datetime.now().isoformat(): db("DELETE FROM bans WHERE user_id=?", (uid,)); return False
    return True
def rate_ok(uid, action="d", cd=1.5):
    if is_admin(uid): return True
    r = db1("SELECT last_ts FROM rate_limits WHERE user_id=? AND action=?", (uid, action))
    if r and time.time() - r["last_ts"] < cd: return False
    db("REPLACE INTO rate_limits(user_id,action,last_ts) VALUES (?,?,?)", (uid, action, time.time())); return True
def clean_t(t):
    t = (t or "").strip()
    for p in ("https://","http://","ftp://"):
        if t.lower().startswith(p): t = t[len(p):]
    return t.split("/")[0].split(":")[0]
def hb(n):
    for u in ("B","KB","MB","GB"):
        if n < 1024: return f"{n:.1f}{u}"
        n /= 1024
    return f"{n:.1f}TB"
def ht(s):
    s = int(s); d,r = divmod(s,86400); h,r = divmod(r,3600); m,_ = divmod(r,60)
    return " ".join(x for x in (f"{d}d" if d else "", f"{h}h" if h else "", f"{m}m" if m else "") if x) or "0m"
def log_act(uid, act, det=""):
    try: db("INSERT INTO analytics(user_id,action,detail,at) VALUES (?,?,?,?)", (uid, act, det[:200], datetime.now().isoformat()))
    except: pass

# ═══ MENUS ═══
def menu_main(uid):
    ai_ok = any(p["icon"]=="🟢" for p in AI.status_all())
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(
        InlineKeyboardButton(f"🧠 AI Studio {'🟢' if ai_ok else '🔴'}", callback_data="ai:home"),
        InlineKeyboardButton("🛠 ابزارها", callback_data="m:tools"),
    )
    kb.add(
        InlineKeyboardButton("🌐 اینترنت آزاد", callback_data="m:net"),
        InlineKeyboardButton("📚 کتابخانه", callback_data="m:lib"),
    )
    if is_admin(uid):
        kb.add(
            InlineKeyboardButton(f"🧿 سلف {'🟢' if SELF.ready else '🔴'}", callback_data="self:panel"),
            InlineKeyboardButton(f"💼 Business {'🟢' if BIZ else '🔴'}", callback_data="biz:panel"),
        )
        kb.add(InlineKeyboardButton("👑 مدیریت", callback_data="adm:panel"))
    kb.add(
        InlineKeyboardButton("⏰ کپسول", callback_data="cap:menu"),
        InlineKeyboardButton("⚙️ تنظیمات", callback_data="m:settings"),
    )
    kb.add(InlineKeyboardButton("📖 راهنما", callback_data="help:main"))
    return kb

def menu_tools():
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(
        InlineKeyboardButton("🎯 پنتست", callback_data="p:menu"),
        InlineKeyboardButton("🛠 امنیتی", callback_data="s:menu"),
        InlineKeyboardButton("🔍 SmartQuery", callback_data="q:menu"),
        InlineKeyboardButton("👁 DeepEye", callback_data="de:menu"),
        InlineKeyboardButton("🔍 WhisperTrace", callback_data="w:menu"),
        InlineKeyboardButton("🔙 خانه", callback_data="m:back"),
    )
    return kb

def menu_net():
    kb = InlineKeyboardMarkup(row_width=2).add(
        InlineKeyboardButton("✨ CDN Scanner", callback_data="net:scan"),
        InlineKeyboardButton("🔗 DNS Resolver", callback_data="net:dns"),
        InlineKeyboardButton("🔙 خانه", callback_data="m:back"))
    return kb

def menu_lib():
    kb = InlineKeyboardMarkup(row_width=2).add(
        InlineKeyboardButton("📖 همه", callback_data="l:all:0"),
        InlineKeyboardButton("🔍 جستجو", callback_data="l:search"),
        InlineKeyboardButton("➕ آپلود", callback_data="l:upload"),
        InlineKeyboardButton("🔙 خانه", callback_data="m:back"))
    return kb

def menu_pentest():
    kb = InlineKeyboardMarkup(row_width=2)
    for l, k in [("🌐 Whois","whois"),("📡 DNS","dns"),("📍 GeoIP","geo"),("🔍 Subdomain","sub"),
                 ("🔌 Port","port"),("🔒 SSL","ssl"),("📂 Dir","dir"),("🔎 Full","full"),
                 ("🔎 Headers","headers"),("🔄 rDNS","rdns"),("🌐 ASN","asn"),
                 ("🤖 robots","robots"),("🕰 Wayback","wayback")]:
        kb.add(InlineKeyboardButton(l, callback_data=f"p:run:{k}"))
    kb.add(InlineKeyboardButton("🔙", callback_data="m:tools"))
    return kb

def menu_sec():
    kb = InlineKeyboardMarkup(row_width=2)
    for l, k in [("🔐 Hash","hash"),("🩸 HIBP","hibp"),("🎲 پسورد","pwd"),("🔐 JWT","jwt"),
                 ("📷 QR ساخت","qr"),("📷 QR خواندن","qrread"),("🧹 EXIF","exif"),("💥 Crack","crack"),
                 ("🔗 URL Expand","urlx"),("🧲 IOC","ioc"),("🧪 CVE","cve"),
                 ("🌐 WebTech","webtech"),("🔎 SubEnum","subenum"),("🔑 پسورد آدیت","pwdaudit")]:
        kb.add(InlineKeyboardButton(l, callback_data=f"s:{k}"))
    kb.add(InlineKeyboardButton("🔙", callback_data="m:tools"))
    return kb

def menu_sq():
    kb = InlineKeyboardMarkup(row_width=2)
    for l, f in [("نام","full_name"),("کد ملی","national_code"),("موبایل","mobile"),
                 ("کارت","card_no"),("نام پدر","father_name"),("تاریخ تولد","birth_date")]:
        kb.add(InlineKeyboardButton(l, callback_data=f"q:fld:{f}"))
    kb.add(InlineKeyboardButton("🔙", callback_data="m:tools"))
    return kb

# ═══ COMMANDS ═══
@bot.message_handler(commands=["start", "help"])
def cmd_start(m):
    reg(m)
    bot.reply_to(m, f"✨ **{OWNER}** ✨\nسلام! انتخاب کن:",
                 reply_markup=menu_main(m.from_user.id), parse_mode="Markdown")

@bot.message_handler(commands=["id"])
def cmd_id(m):
    t = f"🆔 User: `{m.from_user.id}`\n💬 Chat: `{m.chat.id}`"
    if m.reply_to_message: t += f"\n↩️ Reply: `{m.reply_to_message.from_user.id}`"
    bot.reply_to(m, t, parse_mode="Markdown")

@bot.message_handler(commands=["ping"])
def cmd_ping(m):
    t0 = time.time(); msg = bot.reply_to(m, "🏓")
    try: bot.edit_message_text(f"🏓 {int((time.time()-t0)*1000)}ms", m.chat.id, msg.message_id)
    except: pass

@bot.message_handler(commands=["uptime"])
def cmd_uptime(m): bot.reply_to(m, f"⏱ {ht(time.time()-START_TIME)}")

@bot.message_handler(commands=["status"])
def cmd_status(m):
    if not is_admin(m.from_user.id): return
    ai_h = sum(1 for p in AI.status_all() if p["icon"]=="🟢")
    txt = (f"📊 **وضعیت سیستم**\n\n"
           f"🤖 AI: {ai_h}/{len(AI.providers)} سالم\n"
           f"🧿 Self: {'✅' if SELF.ready else '❌'}\n"
           f"💼 Business: {len(BIZ)} اتصال\n"
           f"⏱ آپ‌تایم: {ht(time.time()-START_TIME)}\n"
           f"💾 DB: {hb(os.path.getsize(DB_PATH))}")
    bot.reply_to(m, txt, parse_mode="Markdown")

@bot.message_handler(commands=["doctor"])
def cmd_doctor(m):
    if not is_admin(m.from_user.id): return
    out = ["🩺 **Doctor**", ""]
    out.append(f"✓ Bot: @{BOT_USERNAME or '?'}")
    out.append(f"✓ AI: {len([p for p in AI.status_all() if p['icon']=='🟢'])}/{len(AI.providers)}")
    out.append(f"✓ Telethon: {'✅' if TELETHON_OK else '❌'}")
    out.append(f"✓ Self: {'✅' if SELF.ready else '❌'}")
    out.append(f"✓ Self session: {'✅' if self_k('session') else '❌'}")
    out.append(f"✓ Business: {len(BIZ)}")
    out.append(f"✓ DB: {hb(os.path.getsize(DB_PATH))}")
    out.append(f"✓ Threads: {threading.active_count()}")
    out.append(f"✓ Uptime: {ht(time.time()-START_TIME)}")
    bot.reply_to(m, "\n".join(out), parse_mode="Markdown")

@bot.message_handler(commands=["backup"])
def cmd_backup(m):
    if not is_admin(m.from_user.id): return
    try:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(DB_PATH, "bot.db")
            z.write(SELF_DB, "self.db")
            for f in os.listdir(LIB_DIR):
                fp = os.path.join(LIB_DIR, f)
                if os.path.isfile(fp): z.write(fp, f"library/{f}")
        buf.seek(0); buf.name = f"backup_{datetime.now():%Y%m%d_%H%M}.zip"
        bot.send_document(m.chat.id, buf, caption="📦 backup")
    except Exception as e: bot.reply_to(m, f"❌ {e}")

@bot.message_handler(commands=["support"])
def cmd_support(m):
    txt = m.text.replace("/support","",1).strip()
    if not txt: bot.reply_to(m, "`/support متن`", parse_mode="Markdown"); return
    tid = db("INSERT INTO tickets(user_id,username,message,status,created_at) VALUES (?,?,?,?,?)",
             (m.from_user.id, m.from_user.username or "", txt, "open", datetime.now().isoformat()))
    bot.reply_to(m, f"✅ تیکت #{tid}")
    for a in ADMINS:
        try: bot.send_message(a, f"🎫 #{tid} از @{m.from_user.username or m.from_user.id}\n{txt}\n`/reply {tid} ...`", parse_mode="Markdown")
        except: pass

@bot.message_handler(commands=["reply"])
def cmd_reply(m):
    if not is_admin(m.from_user.id): return
    p = m.text.split(maxsplit=2)
    if len(p)<3 or not p[1].isdigit(): return
    r = db1("SELECT user_id FROM tickets WHERE id=?", (int(p[1]),))
    if not r: bot.reply_to(m, "❌"); return
    try:
        bot.send_message(r["user_id"], f"💬 **پاسخ #{p[1]}:**\n\n{p[2]}", parse_mode="Markdown")
        db("UPDATE tickets SET status='replied',admin_reply=?,replied_at=? WHERE id=?", (p[2], datetime.now().isoformat(), int(p[1])))
        bot.reply_to(m, "✅")
    except Exception as e: bot.reply_to(m, f"❌ {e}")

@bot.message_handler(commands=["broadcast"])
def cmd_bc(m):
    if not is_admin(m.from_user.id): return
    txt = m.text.replace("/broadcast","",1).strip()
    if not txt: return
    users = db("SELECT chat_id FROM users"); ok = fail = 0
    for u in users:
        try: bot.send_message(u["chat_id"], txt); ok += 1; time.sleep(0.05)
        except: fail += 1
    bot.reply_to(m, f"✅{ok} ❌{fail}")

@bot.message_handler(commands=["ban"])
def cmd_ban(m):
    if not is_admin(m.from_user.id): return
    p = m.text.split()
    if len(p)<2 or not p[1].isdigit(): return
    db("REPLACE INTO bans(user_id,reason,banned_at) VALUES (?,?,?)", (int(p[1]), " ".join(p[2:]), datetime.now().isoformat()))
    bot.reply_to(m, "🚫")

@bot.message_handler(commands=["unban"])
def cmd_unban(m):
    if not is_admin(m.from_user.id): return
    p = m.text.split()
    if len(p)>1 and p[1].isdigit(): db("DELETE FROM bans WHERE user_id=?", (int(p[1]),)); bot.reply_to(m, "✅")

@bot.message_handler(commands=["away"])
def cmd_away(m):
    if not is_admin(m.from_user.id): return
    db_set("away", m.text.replace("/away","",1).strip() or "نیستم ✨")
    bot.reply_to(m, "🌙")

@bot.message_handler(commands=["back"])
def cmd_back(m):
    if not is_admin(m.from_user.id): return
    db_del("away"); bot.reply_to(m, "☀️")

@bot.message_handler(commands=["cancel"])
def cmd_cancel(m): bot.reply_to(m, "✅ لغو")

# ═══ FREE CHAT + VOICE ═══
@bot.message_handler(content_types=["voice", "audio"])
def handle_voice(m):
    if banned(m.from_user.id): return
    if not rate_ok(m.from_user.id, "voice", 5): return
    try: bot.send_chat_action(m.chat.id, "typing")
    except: pass
    try:
        fid = m.voice.file_id if m.voice else m.audio.file_id
        data = bot.download_file(bot.get_file(fid).file_path)
        txt = transcribe_voice(data)
        if not txt:
            bot.reply_to(m, "❌ رونویسی در دسترس نیست (کلید Groq با `gsk_` لازمه)")
            return
        bot.reply_to(m, f"🎤 **رونویسی:**\n{txt}")
        if m.chat.type == "private":
            ans = ai_chat(m.from_user.id, m.chat.id, txt, 250)
            if ans: bot.reply_to(m, ans)
    except Exception as e:
        bot.reply_to(m, f"❌ {e}")

@bot.message_handler(func=lambda m: m.chat.type == "private" and m.text and not m.text.startswith("/"))
def free_chat(m):
    if banned(m.from_user.id): return
    if not rate_ok(m.from_user.id, "chat", 2.0): return
    away = db_get("away")
    if away: bot.reply_to(m, away); return
    faq = faq_match(m.text)
    if faq: bot.reply_to(m, faq); return
    try: bot.send_chat_action(m.chat.id, "typing")
    except: pass
    ans = ai_chat(m.from_user.id, m.chat.id, m.text, 250)
    if ans: bot.reply_to(m, ans)
    else:
        kb = InlineKeyboardMarkup().add(InlineKeyboardButton("🔧 AI Studio", callback_data="ai:home"))
        bot.reply_to(m, "⚠️ AI در دسترس نیست.", reply_markup=kb if is_admin(m.from_user.id) else None)

@bot.message_handler(func=lambda m: is_admin(m.from_user.id) and m.text and SELF.feed(m.from_user.id, m.text), content_types=["text"])
def self_bridge(m): pass

# ═══ AI STUDIO ═══
PROMPTS = {
    "friendly": f"تو {OWNER} هستی، فارسی کوتاه و صمیمی. ✨ در آخر.",
    "formal": f"تو {OWNER} هستی، رسمی و مودبانه فارسی.",
    "casual": f"تو {OWNER} هستی، رفیقانه فارسی.",
    "technical": f"تو {OWNER} هستی، پاسخ فنی دقیق با مثال.",
    "concise": f"تو {OWNER} هستی، حداکثر ۲ جمله.",
    "teacher": f"تو {OWNER} هستی، مثل معلم صبور آموزش بده.",
}

def ai_kb(cid=None):
    kb = InlineKeyboardMarkup(row_width=2)
    for p in AI.status_all(): kb.add(InlineKeyboardButton(f"{p['icon']} {p['name']}", callback_data=f"ai:p:{p['name']}"))
    kb.add(InlineKeyboardButton("➕ افزودن", callback_data="wiz:add:0"), InlineKeyboardButton("📊 آمار", callback_data="ai:stats"))
    kb.add(InlineKeyboardButton("💬 Prompt", callback_data="ai:prompt"), InlineKeyboardButton("🔀 Override", callback_data=f"ai:ovr:{cid or 0}"))
    kb.add(InlineKeyboardButton("🧪 تست همه", callback_data="ai:testall"), InlineKeyboardButton("📤 Export", callback_data="ai:export"))
    kb.add(InlineKeyboardButton("🏠 خانه", callback_data="m:back"))
    return kb

def ai_home_txt():
    s = AI.stats_summary()
    act = [p for p in AI.status_all() if p["enabled"]]
    h = [p for p in act if p["icon"]=="🟢"]
    return (f"🧠 **AI Studio**\n\n"
            f"┌ فعال: {len(act)}/{len(AI.providers)}\n"
            f"├ سالم: {len(h)}\n"
            f"├ میانگین: {s['avg_sec']}s\n"
            f"└ مجموع: {s['calls']} درخواست\n\n"
            f"💬 لحن: `{db_get('ai_prompt_name','friendly')}`")

@bot.callback_query_handler(func=lambda c: c.data == "ai:home")
def cb_ai_home(call):
    if not is_admin(call.from_user.id): return
    try: bot.edit_message_text(ai_home_txt(), call.message.chat.id, call.message.message_id, reply_markup=ai_kb(call.message.chat.id), parse_mode="Markdown")
    except: pass
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data == "ai:refresh")
def cb_ai_refresh(call):
    AI.detect_local(); cb_ai_home(call)

@bot.callback_query_handler(func=lambda c: c.data == "ai:testall")
def cb_ai_testall(call):
    bot.answer_callback_query(call.id, "⏳")
    res = []
    for p in AI.status_all():
        ok, _ = AI.test(p["name"]); res.append(f"{'✅' if ok else '❌'} `{p['name']}`")
    try: bot.edit_message_text("🧪 **نتیجه:**\n\n" + "\n".join(res), call.message.chat.id, call.message.message_id, parse_mode="Markdown",
                                reply_markup=InlineKeyboardMarkup().add(InlineKeyboardButton("🔙", callback_data="ai:home")))
    except: pass

@bot.callback_query_handler(func=lambda c: c.data == "ai:stats")
def cb_ai_stats(call):
    s = AI.stats_summary()
    txt = f"📊 **آمار**\n\n┌ کل: {s['calls']}\n├ موفق: {s['success']}\n└ میانگین: {s['avg_sec']}s\n\n"
    for n, st in s["per_provider"].items():
        if st["calls"]: txt += f"• `{n}`: {st['success']}/{st['calls']}\n"
    try: bot.edit_message_text(txt, call.message.chat.id, call.message.message_id, parse_mode="Markdown",
                                reply_markup=InlineKeyboardMarkup(row_width=2).add(
                                    InlineKeyboardButton("🗑 ریست", callback_data="ai:stats_reset"),
                                    InlineKeyboardButton("🔙", callback_data="ai:home")))
    except: pass
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data == "ai:stats_reset")
def cb_ai_reset(call): AI.reset_stats(); cb_ai_stats(call)

@bot.callback_query_handler(func=lambda c: c.data == "ai:export")
def cb_ai_export(call):
    data = json.dumps(AI.export_config(), ensure_ascii=False, indent=2).encode()
    buf = io.BytesIO(data); buf.name = "ai_config.json"
    bot.send_document(call.message.chat.id, buf, caption="📤 AI Config")
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data.startswith("ai:p:"))
def cb_ai_prov(call):
    name = call.data[5:]; p = AI.get(name)
    if not p: return
    h = AI.health.get(name, {}); ok = h.get("ok")
    ic = "🟢" if ok else ("🔴" if ok is False else "⚪")
    st = AI.stats.get(name, {})
    txt = f"{ic} **{p.name}**\n\n┌ نوع: {p.kind}\n├ مدل: `{p.model}`\n├ اولویت: {p.priority}\n├ وضعیت: {'فعال 🟢' if p.enabled else 'خاموش 🔴'}\n└ کلید: {'🔑' if p.api_key else ('🆓' if p.kind=='pollinations' else ('🏠' if 'localhost' in p.base_url or '127.0.0.1' in p.base_url else '🔓'))}\n\n"
    if st.get("calls"): txt += f"📊 {st['success']}/{st['calls']} موفق\n"
    if h.get("error"): txt += f"⚠️ `{h['error'][:100]}`\n"
    kb = InlineKeyboardMarkup(row_width=2).add(
        InlineKeyboardButton("🧪 تست", callback_data=f"ai:test:{name}"),
        InlineKeyboardButton("✏️ مدل", callback_data=f"wiz:model:{name}"),
        InlineKeyboardButton("🔑 کلید", callback_data=f"wiz:key:{name}"),
        InlineKeyboardButton("🎯 اولویت", callback_data=f"wiz:prio:{name}"),
        InlineKeyboardButton("⬆️", callback_data=f"ai:up:{name}"),
        InlineKeyboardButton("⬇️", callback_data=f"ai:dn:{name}"),
        InlineKeyboardButton("🔴 غیرفعال" if p.enabled else "🟢 فعال", callback_data=f"ai:toggle:{name}"),
        InlineKeyboardButton("🗑 حذف", callback_data=f"ai:del:{name}"),
        InlineKeyboardButton("🔙", callback_data="ai:home"))
    try: bot.edit_message_text(txt, call.message.chat.id, call.message.message_id, reply_markup=kb, parse_mode="Markdown")
    except: pass
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data.startswith("ai:test:"))
def cb_ai_test(call):
    name = call.data[8:]; bot.answer_callback_query(call.id, "⏳")
    ok, msg = AI.test(name)
    try: bot.edit_message_text(f"{'✅' if ok else '❌'} `{msg[:200]}`", call.message.chat.id, call.message.message_id, parse_mode="Markdown", reply_markup=InlineKeyboardMarkup().add(InlineKeyboardButton("🔙", callback_data=f"ai:p:{name}")))
    except: pass

@bot.callback_query_handler(func=lambda c: c.data.startswith("ai:toggle:"))
def cb_ai_tog(call):
    name = call.data[10:]
    p = AI.get(name)
    if p:
        AI.update_provider_settings(name, enabled=not p.enabled)
    cb_ai_prov(call)

@bot.callback_query_handler(func=lambda c: c.data.startswith("ai:up:") or c.data.startswith("ai:dn:"))
def cb_ai_ord(call):
    up = call.data.startswith("ai:up:"); name = call.data.split(":",2)[2]
    ordered = AI.all_sorted()
    index = next((position for position, provider in enumerate(ordered) if provider.name == name), None)
    if index is not None:
        swap_index = index - 1 if up else index + 1
        if 0 <= swap_index < len(ordered):
            first, second = ordered[index], ordered[swap_index]
            AI.update_provider_settings(first.name, priority=second.priority)
            AI.update_provider_settings(second.name, priority=first.priority)
    cb_ai_prov(call)

@bot.callback_query_handler(func=lambda c: c.data.startswith("ai:del:"))
def cb_ai_del(call):
    n = call.data[7:]
    try: bot.edit_message_text(f"🗑 حذف `{n}`؟", call.message.chat.id, call.message.message_id, parse_mode="Markdown",
                                reply_markup=InlineKeyboardMarkup().add(
                                    InlineKeyboardButton("✅ بله", callback_data=f"ai:delok:{n}"),
                                    InlineKeyboardButton("🔙 نه", callback_data=f"ai:p:{n}")))
    except: pass
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data.startswith("ai:delok:"))
def cb_ai_delok(call): AI.remove(call.data[9:]); cb_ai_home(call)

@bot.callback_query_handler(func=lambda c: c.data == "ai:prompt")
def cb_ai_prompt(call):
    cur = db_get("ai_prompt_name","friendly")
    kb = InlineKeyboardMarkup(row_width=2)
    for k in PROMPTS: kb.add(InlineKeyboardButton(("✅ " if k==cur else "")+k, callback_data=f"ai:setp:{k}"))
    kb.add(InlineKeyboardButton("✏️ کاستوم", callback_data="ai:pcustom"), InlineKeyboardButton("🔄 ریست", callback_data="ai:preset"))
    kb.add(InlineKeyboardButton("🔙", callback_data="ai:home"))
    try: bot.edit_message_text(f"💬 **Prompt**\nفعلی: `{cur}`", call.message.chat.id, call.message.message_id, reply_markup=kb, parse_mode="Markdown")
    except: pass
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data.startswith("ai:setp:"))
def cb_ai_setp(call):
    k = call.data[8:]; db_set("ai_prompt_name", k); db_set("ai_system_prompt", PROMPTS[k]); cb_ai_prompt(call)

@bot.callback_query_handler(func=lambda c: c.data == "ai:pcustom")
def cb_ai_pcustom(call):
    bot.send_message(call.message.chat.id, "Prompt کاستوم:")
    bot.register_next_step_handler(call.message, lambda m: (db_set("ai_system_prompt", m.text[:2000]), db_set("ai_prompt_name","custom"), bot.reply_to(m, "✅")))
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data == "ai:preset")
def cb_ai_preset(call):
    db_set("ai_prompt_name","friendly"); db_set("ai_system_prompt", PROMPTS["friendly"]); cb_ai_prompt(call)

@bot.callback_query_handler(func=lambda c: c.data.startswith("ai:ovr:"))
def cb_ai_ovr(call):
    cid = int(call.data.split(":",2)[2])
    cur = AI.get_override(cid)
    kb = InlineKeyboardMarkup(row_width=2)
    for p in AI.status_all(): kb.add(InlineKeyboardButton(("✅ " if p["name"]==cur else "")+p["name"], callback_data=f"ai:ovrs:{cid}:{p['name']}"))
    kb.add(InlineKeyboardButton("🔄 خودکار", callback_data=f"ai:ovrc:{cid}"), InlineKeyboardButton("🔙", callback_data="ai:home"))
    try: bot.edit_message_text(f"🔀 **Override** — فعلی: `{cur or 'auto'}`", call.message.chat.id, call.message.message_id, reply_markup=kb, parse_mode="Markdown")
    except: pass
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data.startswith("ai:ovrs:"))
def cb_ai_ovrs(call):
    _,_,c,n = call.data.split(":",3); AI.set_override(int(c), n); bot.answer_callback_query(call.id, "✅")

@bot.callback_query_handler(func=lambda c: c.data.startswith("ai:ovrc:"))
def cb_ai_ovrc(call):
    c = int(call.data.split(":",2)[2]); AI.set_override(c, None); bot.answer_callback_query(call.id, "✅")

# ═══ WIZARD ═══
_w = {}
@bot.callback_query_handler(func=lambda c: c.data.startswith("wiz:"))
def cb_wiz(call):
    if not is_admin(call.from_user.id): return
    parts = call.data.split(":"); k = parts[1]
    if k == "add" and int(parts[2]) == 0:
        _w[call.from_user.id] = {}
        bot.send_message(call.message.chat.id, "✨ **افزودن Provider** ۱/۵\n📝 نام:")
        bot.register_next_step_handler(call.message, _wz_name); bot.answer_callback_query(call.id); return
    if k == "add" and int(parts[2]) == 1:
        _w[call.from_user.id]["kind"] = parts[3]
        d = {"openai":"https://api.example.com/v1","ollama":"http://localhost:11434","huggingface":"https://api-inference.huggingface.co","pollinations":"https://text.pollinations.ai"}[parts[3]]
        _w[call.from_user.id]["d"] = d
        bot.send_message(call.message.chat.id, f"✨ ۳/۵\n🌐 آدرس (یا `default`):\n`{d}`")
        bot.register_next_step_handler(call.message, _wz_url); bot.answer_callback_query(call.id); return
    n = parts[2]
    if k == "model": bot.send_message(call.message.chat.id, f"مدل برای `{n}`:"); bot.register_next_step_handler(call.message, lambda m: _setm(m,n))
    elif k == "key": bot.send_message(call.message.chat.id, f"کلید برای `{n}` (یا `none`):"); bot.register_next_step_handler(call.message, lambda m: _setk(m,n))
    elif k == "prio": bot.send_message(call.message.chat.id, f"اولویت برای `{n}` (0-100):"); bot.register_next_step_handler(call.message, lambda m: _setp(m,n))
    bot.answer_callback_query(call.id)

def _wz_name(m):
    if not m.text: return
    _w[m.from_user.id]["name"] = m.text.strip()[:30]
    kb = InlineKeyboardMarkup(row_width=2).add(
        InlineKeyboardButton("OpenAI", callback_data="wiz:add:1:openai"),
        InlineKeyboardButton("Ollama", callback_data="wiz:add:1:ollama"),
        InlineKeyboardButton("HF", callback_data="wiz:add:1:huggingface"),
        InlineKeyboardButton("Pollinations", callback_data="wiz:add:1:pollinations"))
    bot.send_message(m.chat.id, "✨ ۲/۵\n🔧 نوع:", reply_markup=kb)

def _wz_url(m):
    if not m.text: return
    _w[m.from_user.id]["url"] = _w[m.from_user.id]["d"] if m.text.strip()=="default" else m.text.strip()
    bot.send_message(m.chat.id, "✨ ۴/۵\n📦 مدل:"); bot.register_next_step_handler(m, _wz_model)

def _wz_model(m):
    if not m.text: return
    _w[m.from_user.id]["model"] = m.text.strip()
    bot.send_message(m.chat.id, "✨ ۵/۵\n🔑 API Key (یا `none`):"); bot.register_next_step_handler(m, _wz_key)

def _wz_key(m):
    if not m.text: return
    k = "" if m.text.strip().lower()=="none" else m.text.strip()
    d = _w.pop(m.from_user.id, None)
    try: bot.delete_message(m.chat.id, m.message_id)
    except: pass
    if d:
        try:
            AI.add(Provider(name=d["name"], kind=d["kind"], base_url=d["url"], model=d["model"], api_key=k, priority=50))
        except (RuntimeError, ValueError):
            bot.send_message(m.chat.id, "❌ ذخیره امن کلید ممکن نیست؛ یک Keyring معتبر یا متغیر محیطی Provider تنظیم کن")
            return
        bot.send_message(
            m.chat.id,
            f"✅ `{d['name']}` اضافه شد",
            reply_markup=InlineKeyboardMarkup().add(InlineKeyboardButton("🏠 AI", callback_data="ai:home")),
            parse_mode="Markdown",
        )

def _setm(m, n):
    if not AI.get(n) or not m.text:
        return
    try:
        AI.update_provider_settings(n, model=m.text.strip())
        bot.reply_to(m, "✅ مدل ذخیره شد")
    except (TypeError, ValueError):
        bot.reply_to(m, "❌ نام مدل نامعتبر است")
def _setk(m, n):
    p = AI.get(n)
    result = "❌ ذخیره امن انجام نشد؛ Keyring معتبر سیستم‌عامل در دسترس نیست"
    if p and m.text:
        try:
            if m.text.strip().lower() == "none":
                AI.remove_api_key(n)
                result = "✅ کلید محلی حذف شد"
            else:
                AI.set_api_key(n, m.text.strip())
                result = "✅ کلید در فضای امن سیستم ذخیره شد"
        except (RuntimeError, ValueError):
            result = "❌ ذخیره امن ممکن نیست؛ از متغیر محیطی مختص Provider استفاده کن"
    try:
        bot.delete_message(m.chat.id, m.message_id)
    except Exception:
        pass
    bot.send_message(m.chat.id, result)
def _setp(m, n):
    if m.text and m.text.strip().isdigit():
        p = AI.get(n)
        if p: p.priority = int(m.text.strip()); AI._save(); bot.reply_to(m, "✅")

# ═══ HELP (comprehensive) ═══
HELP_TEXT = {
    "main": (
        "📖 **راهنمای MR_SIAVASH ELITE**\n\n"
        "این ربات یک دستیار همه‌کاره است:\n\n"
        "🧠 **AI Studio** — هوش مصنوعی چندگانه (لوکال + رایگان + ابری)\n"
        "🛠 **ابزارها** — پنتست، امنیت، SmartQuery، DeepEye، WhisperTrace\n"
        "🌐 **اینترنت آزاد** — CDN Scanner و DNS\n"
        "📚 **کتابخانه** — آپلود و جستجوی محتوا\n"
        "🧿 **سلف** — پاسخ خودکار روی اکانت شخصی (ادمین)\n"
        "💼 **Business** — پاسخ خودکار PV رسمی (ادمین)\n"
        "⏰ **کپسول** — پیام به آینده\n\n"
        "برای راهنمای هر بخش، روی دکمه بزن 👇"
    ),
    "ai": (
        "🧠 **AI Studio**\n\n"
        "این بخش به تو اجازه می‌دهد:\n\n"
        "**۱. مشاهده وضعیت:**\n"
        "هر Provider با آیکون نمایش داده می‌شود:\n"
        "🟢 = سالم · 🔴 = خطا · ⚪ = تست نشده\n\n"
        "**۲. انواع کلید:**\n"
        "🏠 = لوکال (Ollama روی سیستم خودت)\n"
        "🆓 = رایگان (Pollinations — بدون کلید)\n"
        "🔑 = ابری با کلید API\n\n"
        "**۳. افزودن Provider جدید:**\n"
        "دکمه «➕ افزودن» → ویزارد ۵ مرحله‌ای:\n"
        "نام → نوع → آدرس → مدل → کلید\n\n"
        "**۴. ترتیب اهمیت:**\n"
        "اولویت کمتر = زودتر امتحان می‌شود\n"
        "با ⬆️⬇️ ترتیب رو عوض کن\n\n"
        "**۵. Prompt:**\n"
        "لحن AI رو از کتابخانه انتخاب کن\n"
        "یا کاستوم بنویس\n\n"
        "**۶. Override:**\n"
        "برای یک چت خاص، Provider خاص انتخاب کن\n\n"
        "**💡 نکته:** اگه Groq خطا داد، احتمالاً کلیدت با `gsk_` شروع نمی‌شود. برو `console.groq.com` کلید جدید بگیر."
    ),
    "self": (
        "🧿 **سلف (Self Engine)**\n\n"
        "**چیه؟** ربات به اکانت تلگرام خودت وصل می‌شود و به جای تو جواب می‌دهد.\n\n"
        "**نیازمندی‌ها:**\n"
        "• `SELF_API_ID` و `SELF_API_HASH` از `my.telegram.org`\n"
        "• شماره تلفن اکانت\n"
        "• کد ورود تلگرام + رمز 2FA (اگه داری)\n\n"
        "**مراحل ورود:**\n"
        "۱. دکمه «🔑 Login»\n"
        "۲. شماره با `+98` (مثل `+989123456789`)\n"
        "۳. کد ۵ رقمی که تلگرام می‌فرسته\n"
        "۴. رمز 2FA (اگه داری)\n\n"
        "**قابلیت‌ها:**\n"
        "• قوانین پاسخ خودکار\n"
        "• AI Fallback (اگه قانون نبود، AI جواب می‌ده)\n"
        "• دشمن (Enemies) — بلاک خودکار\n"
        "• سکوت (Mutes) — حذف پیام\n"
        "• AFK — پیام خودکار\n"
        "• نشست‌های فعال\n\n"
        "**⚠️ هشدار:** مسئولیت استفاده از سلف با خودت است. تلگرام ممکنه اکانت رو محدود کنه."
    ),
    "tools": (
        "🛠 **ابزارها**\n\n"
        "**🎯 پنتست:**\n"
        "• Whois — اطلاعات دامنه\n"
        "• DNS — رکوردهای A/MX/NS/TXT\n"
        "• GeoIP — موقعیت IP\n"
        "• Subdomain — کشف ساب‌دامنه\n"
        "• Port — اسکن پورت‌های باز\n"
        "• SSL — گواهی و cipher\n"
        "• Dir — Bruteforce دایرکتوری\n"
        "• Full — همه با هم\n"
        "• Headers — تحلیل امنیتی هدرها\n"
        "• rDNS — Reverse DNS\n"
        "• ASN — اطلاعات ASN\n"
        "• robots — robots.txt و sitemap\n"
        "• Wayback — آرشیو گذشته\n\n"
        "**🛠 امنیتی:**\n"
        "• Hash — MD5/SHA + Base64\n"
        "• HIBP — تست پسورد لو رفته\n"
        "• پسورد — تولید قوی\n"
        "• JWT — Decode توکن\n"
        "• QR — ساخت و خواندن\n"
        "• EXIF — پاک کردن متادیتا\n"
        "• Crack — شکستن هش\n"
        "• URL Expand — باز کردن لینک کوتاه\n"
        "• IOC — استخراج IP/URL/Email\n"
        "• CVE — جستجوی آسیب‌پذیری\n"
        "• WebTech — شناسایی فناوری\n"
        "• SubEnum — کشف ساب‌دامنه منفعل\n\n"
        "**🔍 SmartQuery:**\n"
        "جستجو در دیتابیس‌های نفوذی\n"
        "کد ملی، موبایل، کارت، نام\n\n"
        "**👁 DeepEye:**\n"
        "تحلیل فایل: متادیتا + Hash + داده حساس\n\n"
        "**🔍 WhisperTrace:**\n"
        "تحلیل روانشناختی متن"
    ),
    "admin": (
        "👑 **مدیریت**\n\n"
        "**دستورات:**\n"
        "`/admin` — پنل اصلی\n"
        "`/doctor` — بررسی سلامت\n"
        "`/status` — وضعیت سیستم\n"
        "`/backup` — بکاپ DB\n"
        "`/broadcast متن` — همگانی\n"
        "`/ban <id>` — بن\n"
        "`/unban <id>` — آنبن\n"
        "`/away متن` — دور از دسترس\n"
        "`/back` — برگشت\n"
        "`/reply <tid> متن` — پاسخ تیکت\n\n"
        "**بخش‌ها:**\n"
        "• 🎫 تیکت‌ها — پیام‌های کاربران\n"
        "• 📢 Broadcast — ارسال همگانی\n"
        "• 🩺 Doctor — بررسی سریع"
    ),
    "trouble": (
        "🔧 **رفع مشکلات**\n\n"
        "**AI جواب نمی‌دهد:**\n"
        "→ `/ai` → 🧪 تست همه\n"
        "→ چک کن کلید `gsk_` باشد (نه `xai-`)\n"
        "→ Pollinations بدون کلید کار می‌کند\n\n"
        "**سلف جواب نمی‌دهد:**\n"
        "→ `/self` → وضعیت\n"
        "→ مطمئن شو session موجود است\n"
        "→ اگه نبود دوباره Login کن\n\n"
        "**Business کار نمی‌کند:**\n"
        "→ `/business` → Toggle روشن باشد\n"
        "→ تلگرام → Settings → Business → Chatbots اضافه کن\n\n"
        "**منو باز نمی‌شود:**\n"
        "→ `/start` بزن\n"
        "→ اگه ادمین نیستی، فقط AI chat داری\n\n"
        "**خطای 409:**\n"
        "→ webhook قبلی مانده\n"
        "→ ربات خودکار پاک می‌کند\n\n"
        "**خطای 401:**\n"
        "→ توکن اشتباه\n"
        "→ BotFather → /revoke → توکن جدید\n\n"
        "**خطای Read timeout:**\n"
        "→ فیلترینگ — پروکسی SOCKS5 تنظیم کن"
    )
}

@bot.callback_query_handler(func=lambda c: c.data.startswith("help:"))
def cb_help(call):
    key = call.data[5:]
    txt = HELP_TEXT.get(key, HELP_TEXT["main"])
    kb = InlineKeyboardMarkup(row_width=2).add(
        InlineKeyboardButton("🧠 AI", callback_data="help:ai"),
        InlineKeyboardButton("🧿 سلف", callback_data="help:self"),
        InlineKeyboardButton("🛠 ابزارها", callback_data="help:tools"),
        InlineKeyboardButton("👑 مدیریت", callback_data="help:admin"),
        InlineKeyboardButton("🔧 رفع مشکل", callback_data="help:trouble"),
        InlineKeyboardButton("🏠 خانه", callback_data="m:back"))
    try: bot.edit_message_text(txt, call.message.chat.id, call.message.message_id, reply_markup=kb, parse_mode="Markdown")
    except: pass
    bot.answer_callback_query(call.id)

# ═══ BACK ═══
@bot.callback_query_handler(func=lambda c: c.data == "m:back")
def cb_back(call):
    try: bot.edit_message_text(f"✨ **{OWNER}** ✨", call.message.chat.id, call.message.message_id, reply_markup=menu_main(call.from_user.id), parse_mode="Markdown")
    except: bot.send_message(call.message.chat.id, "منو", reply_markup=menu_main(call.from_user.id))
    bot.answer_callback_query(call.id)

# ═══ TOOLS ═══
@bot.callback_query_handler(func=lambda c: c.data == "m:tools")
def cb_tools(call):
    try: bot.edit_message_text("🛠 **ابزارها**", call.message.chat.id, call.message.message_id, reply_markup=menu_tools())
    except: pass
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data == "m:net")
def cb_net(call):
    try: bot.edit_message_text("🌐 **اینترنت آزاد**", call.message.chat.id, call.message.message_id, reply_markup=menu_net())
    except: pass
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data == "m:lib")
def cb_lib(call):
    try: bot.edit_message_text("📚 **کتابخانه**", call.message.chat.id, call.message.message_id, reply_markup=menu_lib())
    except: pass
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data == "m:settings")
def cb_set(call):
    kb = InlineKeyboardMarkup().add(
        InlineKeyboardButton("🌙 Away", callback_data="set:away"),
        InlineKeyboardButton("☀️ برگشت", callback_data="set:back"),
        InlineKeyboardButton("🏠", callback_data="m:back"))
    try: bot.edit_message_text("⚙️ **تنظیمات**", call.message.chat.id, call.message.message_id, reply_markup=kb)
    except: pass
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data == "set:away")
def cb_set_away(call):
    bot.send_message(call.message.chat.id, "پیام Away:")
    bot.register_next_step_handler(call.message, lambda m: (db_set("away", m.text), bot.reply_to(m, "🌙")))
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data == "set:back")
def cb_set_back(call): db_del("away"); bot.answer_callback_query(call.id, "☀️")

# ═══ PENTEST ═══
@bot.callback_query_handler(func=lambda c: c.data == "p:menu")
def cb_p(call):
    try: bot.edit_message_text("🎯 **پنتست**", call.message.chat.id, call.message.message_id, reply_markup=menu_pentest())
    except: pass
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data.startswith("p:run:"))
def cb_p_run(call):
    tool = call.data[6:]
    bot.send_message(call.message.chat.id, f"🎯 {tool}\nهدف:")
    bot.register_next_step_handler(call.message, lambda m: _ex_pentest(m, tool))
    bot.answer_callback_query(call.id)

def _ex_pentest(m, tool):
    if not m.text: return
    t = clean_t(m.text); bot.send_chat_action(m.chat.id, "typing")
    try:
        if tool=="whois" and whois:
            w = whois.whois(t)
            r = f"🌐 **{t}**\nRegistrar: {w.registrar or '—'}\nCreated: {w.creation_date}\nExpires: {w.expiration_date}"
        elif tool=="dns" and dns:
            out=[]
            for rec in ("A","AAAA","MX","NS","TXT","CNAME"):
                try: a = dns.resolver.resolve(t, rec); out.append(f"{rec}: {', '.join(str(x) for x in a[:3])}")
                except: out.append(f"{rec}: —")
            r = "\n".join(out)
        elif tool=="geo":
            g = HTTP.get(f"http://ip-api.com/json/{t}", timeout=10).json()
            r = f"📍 {g.get('country')}/{g.get('city')}\n{g.get('isp')}\n{g.get('org')}" if g.get("status")=="success" else "❌"
        elif tool=="sub" and dns:
            f=[]
            for s in ("www","mail","api","dev","admin","test","cdn","app"):
                try: dns.resolver.resolve(f"{s}.{t}","A"); f.append(f"✅ {s}.{t}")
                except: pass
            r = "\n".join(f) if f else "❌"
        elif tool=="port":
            try: ip = socket.gethostbyname(t)
            except: r = "❌"; bot.reply_to(m, r); return
            def _s(p):
                try:
                    with socket.socket() as s:
                        s.settimeout(1)
                        if s.connect_ex((ip,p))==0:
                            try: return f"✅ {p} ({socket.getservbyport(p,'tcp')})"
                            except: return f"✅ {p}"
                except: pass
            with ThreadPoolExecutor(max_workers=15) as ex:
                res = [x for x in ex.map(_s, [21,22,23,25,53,80,110,443,445,993,3306,3389,5900,8080,8443]) if x]
            r = f"🔓 {ip}\n" + "\n".join(res) if res else "❌"
        elif tool=="ssl":
            ctx = ssl.create_default_context()
            with socket.create_connection((t,443), timeout=5) as s, ctx.wrap_socket(s, server_hostname=t) as ss:
                c = ss.getpeercert(); iss = dict(x[0] for x in c.get("issuer",[]))
                r = f"🔒 SSL\nIssuer: {iss.get('organizationName','—')}\nExpires: {c.get('notAfter')}"
        elif tool=="dir":
            def _d(d):
                try:
                    resp = HTTP.get(f"http://{t}/{d}/", timeout=3, allow_redirects=False)
                    if resp.status_code==200: return f"✅ /{d}/"
                    if resp.status_code==403: return f"🔒 /{d}/"
                except: pass
            with ThreadPoolExecutor(max_workers=6) as ex:
                res = [x for x in ex.map(_d, ["admin","login","backup","api","config",".git",".env"]) if x]
            r = "\n".join(res) if res else "❌"
        elif tool=="full":
            parts=[]
            try: parts.append(_ex_pentest_str(t, "whois"))
            except: pass
            try: parts.append(_ex_pentest_str(t, "dns"))
            except: pass
            try: parts.append(_ex_pentest_str(t, "port"))
            except: pass
            r = "\n\n".join(parts)
        elif tool=="headers":
            if not t.startswith("http"): t = "https://" + t
            resp = HTTP.get(t, timeout=10, verify=False)
            sec={"Strict-Transport-Security":"HSTS","Content-Security-Policy":"CSP","X-Frame-Options":"Anti-Click","X-Content-Type-Options":"Anti-MIME","Referrer-Policy":"Referrer"}
            sc = sum(1 for h in sec if h.lower() in [k.lower() for k in resp.headers])
            r = f"🔍 {t} ({resp.status_code})\nSecurity: {sc}/{len(sec)}"
        elif tool=="rdns":
            try: ip = socket.gethostbyname(t)
            except: ip = t
            try:
                h,_,_ = socket.gethostbyaddr(ip); r = f"🔄 {ip}\n{h}"
            except: r = f"❌ {ip}"
        elif tool=="asn":
            try: ip = socket.gethostbyname(t)
            except: ip = t
            j = HTTP.get(f"https://api.bgpview.io/ip/{ip}", timeout=10).json()
            p = j.get("data",{}).get("prefixes",[])
            r = f"🌐 AS{p[0]['asn']['asn']} ({p[0]['asn']['name']})" if p else "❌"
        elif tool=="robots":
            if not t.startswith("http"): t = "https://" + t
            r = ""
            for path in ("/robots.txt","/sitemap.xml"):
                try:
                    resp = HTTP.get(t.rstrip("/")+path, timeout=8, verify=False)
                    r += f"**{path}** {'✅' if resp.status_code==200 else '❌'}\n"
                except: r += f"**{path}** ❌\n"
        elif tool=="wayback":
            if not t.startswith("http"): t = "https://" + t
            j = HTTP.get(f"http://archive.org/wayback/available?url={urllib.parse.quote(t)}", timeout=10).json()
            s = j.get("archived_snapshots",{}).get("closest",{})
            r = f"🕰 {s.get('timestamp','—')}\n{s.get('url','—')}"
        else: r = "❌ ابزار ناشناخته"
    except Exception as e: r = f"❌ {e}"
    bot.reply_to(m, r, parse_mode="Markdown")

def _ex_pentest_str(t, tool):
    try:
        if tool=="whois" and whois:
            w = whois.whois(t); return f"Whois: {w.registrar}"
        if tool=="dns" and dns:
            try: return f"A: {dns.resolver.resolve(t,'A')[0]}"
            except: return "DNS: —"
        if tool=="port":
            try: ip = socket.gethostbyname(t)
            except: return "Port: —"
            r=[]
            for p in (80,443,22):
                try:
                    with socket.socket() as s:
                        s.settimeout(1)
                        if s.connect_ex((ip,p))==0: r.append(str(p))
                except: pass
            return f"Ports open: {','.join(r) or '—'}"
    except: return f"{tool}: —"

# ═══ SECURITY ═══
@bot.callback_query_handler(func=lambda c: c.data == "s:menu")
def cb_s(call):
    try: bot.edit_message_text("🛠 **امنیتی**", call.message.chat.id, call.message.message_id, reply_markup=menu_sec())
    except: pass
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data.startswith("s:"))
def cb_s_run(call):
    k = call.data[2:]
    prompts = {"hash":"`action text`\nb64enc,b64dec,md5,sha256,urlenc","hibp":"پسورد:","pwd":"طول (خالی=16):",
               "jwt":"JWT:","qr":"متن/URL:","qrread":"عکس QR:","exif":"عکس:","crack":"هش:",
               "urlx":"URL:","ioc":"متن:","cve":"CVE/محصول:","webtech":"URL:","subenum":"دامنه:","pwdaudit":"لیست پسوردها (خط‌به‌خط):"}
    if k not in prompts: bot.answer_callback_query(call.id); return
    bot.send_message(call.message.chat.id, prompts[k])
    bot.register_next_step_handler(call.message, lambda m: _ex_sec(m, k))
    bot.answer_callback_query(call.id)

def _ex_sec(m, k):
    try:
        if k=="hash":
            if not m.text: return
            p = m.text.split(maxsplit=1)
            if len(p)<2: return
            a, t = p[0].lower(), p[1]
            if a=="b64enc": r = base64.b64encode(t.encode()).decode()
            elif a=="b64dec": r = base64.b64decode(t.encode()).decode()
            elif a=="urlenc": r = urllib.parse.quote(t)
            elif a in ("md5","sha1","sha256","sha512"):
                hh = hashlib.new(a); hh.update(t.encode()); r = hh.hexdigest()
            else: r = "❌"
            bot.reply_to(m, f"`{r}`", parse_mode="Markdown")
        elif k=="hibp":
            if not m.text: return
            hh = hashlib.sha1(m.text.encode()).hexdigest().upper()
            resp = HTTP.get(f"https://api.pwnedpasswords.com/range/{hh[:5]}", timeout=5)
            cnt = 0
            for ln in resp.text.splitlines():
                if ln.split(":")[0] == hh[5:]: cnt = int(ln.split(":")[1]); break
            try: bot.delete_message(m.chat.id, m.message_id)
            except: pass
            bot.reply_to(m, f"{'⚠️ لو رفته!' if cnt else '✅ لو نرفته'} ({cnt:,})")
        elif k=="pwd":
            n = int(m.text.strip()) if m.text.strip().isdigit() else 16
            cs = string.ascii_letters + string.digits + "!@#$%^&*"
            bot.reply_to(m, f"🎲 `{''.join(secrets.choice(cs) for _ in range(n))}`", parse_mode="Markdown")
        elif k=="jwt":
            try:
                p = m.text.split("."); hh = json.loads(base64.urlsafe_b64decode(p[0] + "=="))
                pl = json.loads(base64.urlsafe_b64decode(p[1] + "=="))
                bot.reply_to(m, f"**Header:**\n```\n{json.dumps(hh,indent=2)}\n```\n**Payload:**\n```\n{json.dumps(pl,indent=2)}\n```", parse_mode="Markdown")
            except: bot.reply_to(m, "❌")
        elif k=="qr":
            if not qrcode: bot.reply_to(m, "❌ qrcode نصب نیست"); return
            img = qrcode.make(m.text); buf = io.BytesIO(); img.save(buf, format="PNG"); buf.seek(0); buf.name = "qr.png"
            bot.send_photo(m.chat.id, buf)
        elif k=="qrread":
            if not m.photo or not pyzbar: bot.reply_to(m, "❌ pyzbar نصب نیست"); return
            data = bot.download_file(bot.get_file(m.photo[-1].file_id).file_path)
            img = Image.open(io.BytesIO(data)); res = pyzbar(img)
            bot.reply_to(m, "\n".join(f"📷 {r.data.decode()}" for r in res) if res else "❌")
        elif k=="exif":
            if not m.photo or not Image: bot.reply_to(m, "❌"); return
            data = bot.download_file(bot.get_file(m.photo[-1].file_id).file_path)
            img = Image.open(io.BytesIO(data)); clean = Image.new(img.mode, img.size); clean.putdata(list(img.getdata()))
            buf = io.BytesIO(); clean.save(buf, format="PNG"); buf.seek(0); buf.name = "clean.png"
            bot.send_document(m.chat.id, buf, caption="🧹 EXIF حذف شد")
        elif k=="crack":
            h = m.text.strip().lower()
            if len(h) == 32:
                resp = HTTP.get(f"https://www.nitrxgen.net/md5db/{h}", timeout=10)
                if resp.status_code == 200 and resp.text.strip(): bot.reply_to(m, f"💥 `{resp.text.strip()}`", parse_mode="Markdown"); return
            bot.reply_to(m, "❌ پیدا نشد")
        elif k=="urlx":
            chain = [m.text.strip()]
            if not chain[0].startswith("http"): chain[0] = "https://" + chain[0]
            try:
                for _ in range(10):
                    resp = HTTP.head(chain[-1], timeout=10, allow_redirects=False, verify=False)
                    if resp.status_code in (301,302,303,307,308) and "Location" in resp.headers:
                        nx = urllib.parse.urljoin(chain[-1], resp.headers["Location"])
                        if nx in chain: break
                        chain.append(nx)
                    else: break
            except: pass
            bot.reply_to(m, "\n".join(f"{i+1}. `{u}`" for i,u in enumerate(chain)), parse_mode="Markdown")
        elif k=="ioc":
            iocs = {"IP": set(), "Domain": set(), "URL": set(), "Email": set(), "MD5": set()}
            t = m.text
            for mt in re.finditer(r'https?://[^\s<>"\'()]+', t): iocs["URL"].add(mt.group())
            for mt in re.finditer(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}', t): iocs["Email"].add(mt.group())
            for mt in re.finditer(r'\b(?:\d{1,3}\.){3}\d{1,3}\b', t):
                try: socket.inet_aton(mt.group()); iocs["IP"].add(mt.group())
                except: pass
            for mt in re.finditer(r'\b[a-fA-F0-9]{32}\b', t): iocs["MD5"].add(mt.group())
            txt = ""
            for kk, vv in iocs.items():
                if vv: txt += f"**{kk}** ({len(vv)}):\n" + "\n".join(f"`{x}`" for x in list(vv)[:5]) + "\n\n"
            bot.reply_to(m, txt or "❌", parse_mode="Markdown")
        elif k=="cve":
            try:
                j = HTTP.get(f"https://cve.circl.lu/api/search/{urllib.parse.quote(m.text.strip())}", timeout=10).json()
                r = "\n\n".join(f"**{x.get('id','')}**\n{x.get('summary','')[:200]}" for x in j[:5])
                bot.reply_to(m, r or "❌", parse_mode="Markdown")
            except: bot.reply_to(m, "❌")
        elif k=="webtech":
            url = m.text.strip()
            if not url.startswith("http"): url = "https://" + url
            resp = HTTP.get(url, timeout=10, verify=False, headers={"User-Agent":"Mozilla/5.0"})
            tech = []
            if resp.headers.get("Server"): tech.append(f"Server: {resp.headers['Server']}")
            if resp.headers.get("X-Powered-By"): tech.append(f"Powered: {resp.headers['X-Powered-By']}")
            bot.reply_to(m, "\n".join(f"• {t}" for t in tech) if tech else "❌")
        elif k=="subenum":
            try:
                j = HTTP.get(f"https://crt.sh/?q=%25.{m.text.strip()}&output=json", timeout=15).json()
                subs = set()
                for e in j:
                    for s in e.get("name_value","").split("\n"):
                        s = s.strip().lstrip("*.")
                        if s and m.text.strip() in s: subs.add(s)
                bot.reply_to(m, "\n".join(f"• {s}" for s in sorted(subs)[:30]) or "❌")
            except: bot.reply_to(m, "❌")
        elif k=="pwdaudit":
            if not m.text: return
            lines = [x.strip() for x in m.text.split("\n") if x.strip()]
            out = "🔑 **آدیت:**\n\n"
            for pw in lines[:20]:
                hh = hashlib.sha1(pw.encode()).hexdigest().upper()
                try:
                    resp = HTTP.get(f"https://api.pwnedpasswords.com/range/{hh[:5]}", timeout=3)
                    cnt = 0
                    for ln in resp.text.splitlines():
                        if ln.split(":")[0] == hh[5:]: cnt = int(ln.split(":")[1]); break
                    out += f"{'🔴' if cnt else '🟢'} `{pw[:20]}` ({cnt:,})\n"
                except: out += f"⚪ `{pw[:20]}`\n"
                time.sleep(0.2)
            bot.reply_to(m, out, parse_mode="Markdown")
    except Exception as e: bot.reply_to(m, f"❌ {e}")

# ═══ SMARTQUERY ═══
@bot.callback_query_handler(func=lambda c: c.data == "q:menu")
def cb_q(call):
    try: bot.edit_message_text("🔍 **SmartQuery**", call.message.chat.id, call.message.message_id, reply_markup=menu_sq())
    except: pass
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data.startswith("q:fld:"))
def cb_q_fld(call):
    f = call.data[6:]
    bot.send_message(call.message.chat.id, f"🔍 {f}:")
    bot.register_next_step_handler(call.message, lambda m: _ex_q(m, f))
    bot.answer_callback_query(call.id)

def _ex_q(m, f):
    if not m.text: return
    if not os.path.isdir(BREACH_DIR) or not os.listdir(BREACH_DIR):
        bot.reply_to(m, "❌ دیتابیس breach خالی است (فایل .db در data/breach/ بذار)"); return
    rows = []
    exact = {"national_code","card_no","mobile","account_number"}
    for dbp in [os.path.join(BREACH_DIR,x) for x in os.listdir(BREACH_DIR) if x.endswith(".db")]:
        try:
            c = _cx(dbp)
            cond = f"{f}=?" if f in exact else f"{f} LIKE ?"
            p = m.text.strip() if f in exact else f"%{m.text.strip()}%"
            for r in c.execute(f"SELECT * FROM people WHERE {cond} LIMIT 50", (p,)):
                rows.append({k: (r[k] or "—") for k in r.keys()})
            c.close()
        except: pass
    if not rows: bot.reply_to(m, "❌"); return
    txt = f"🔍 **{len(rows)} نتیجه:**\n\n"
    for i, r in enumerate(rows[:8], 1):
        txt += f"{i}. **{r.get('full_name','—')}**\n🆔 {r.get('national_code','—')}\n"
        if r.get("mobile") and r["mobile"] != "—": txt += f"📱 {r['mobile']}\n"
        if r.get("card_no") and r["card_no"] != "—": txt += f"💳 {r['card_no']}\n"
        txt += "\n"
    buf = io.BytesIO(json.dumps(rows[:50], ensure_ascii=False, indent=2).encode()); buf.name = "results.json"
    bot.reply_to(m, txt, parse_mode="Markdown")
    bot.send_document(m.chat.id, buf, caption=f"📊 {len(rows)} نتایج کامل")

# ═══ LIBRARY ═══
@bot.callback_query_handler(func=lambda c: c.data.startswith("l:all:"))
def cb_l_all(call):
    p = int(call.data[6:]); per = 5
    rows = db("SELECT * FROM library ORDER BY id DESC LIMIT ? OFFSET ?", (per, p*per))
    total = db1("SELECT COUNT(*) c FROM library")["c"]
    if not rows: bot.edit_message_text("خالی", call.message.chat.id, call.message.message_id); return
    txt = f"📚 صفحه {p+1}\n\n"
    kb = InlineKeyboardMarkup(row_width=1)
    for r in rows:
        txt += f"📄 **{r['title'][:40]}** (👍{r['likes']})\n"
        kb.add(InlineKeyboardButton(r["title"][:30], callback_data=f"l:view:{r['id']}"))
    nav = []
    if p>0: nav.append(InlineKeyboardButton("◀️", callback_data=f"l:all:{p-1}"))
    if (p+1)*per < total: nav.append(InlineKeyboardButton("▶️", callback_data=f"l:all:{p+1}"))
    if nav: kb.add(*nav)
    kb.add(InlineKeyboardButton("🔙", callback_data="m:lib"))
    try: bot.edit_message_text(txt, call.message.chat.id, call.message.message_id, reply_markup=kb, parse_mode="Markdown")
    except: pass
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data.startswith("l:view:"))
def cb_l_view(call):
    lid = int(call.data[7:]); r = db1("SELECT * FROM library WHERE id=?", (lid,))
    if not r: return
    db("UPDATE library SET views=views+1 WHERE id=?", (lid,))
    txt = f"📄 **{r['title']}**\n👍{r['likes']} 👁{r['views']+1}\n\n{(r['content'] or '')[:3000]}"
    kb = InlineKeyboardMarkup().add(InlineKeyboardButton("👍 لایک", callback_data=f"l:like:{lid}"), InlineKeyboardButton("🔙", callback_data="m:lib"))
    try: bot.edit_message_text(txt, call.message.chat.id, call.message.message_id, reply_markup=kb, parse_mode="Markdown")
    except: pass
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data.startswith("l:like:"))
def cb_l_like(call):
    db("UPDATE library SET likes=likes+1 WHERE id=?", (int(call.data[7:]),))
    bot.answer_callback_query(call.id, "👍")

@bot.callback_query_handler(func=lambda c: c.data == "l:search")
def cb_l_search(call):
    bot.send_message(call.message.chat.id, "🔍 کلمه:")
    bot.register_next_step_handler(call.message, _ex_lib_search)
    bot.answer_callback_query(call.id)

def _ex_lib_search(m):
    if not m.text: return
    q = m.text.strip()
    rows = db("SELECT * FROM library WHERE title LIKE ? OR content LIKE ? LIMIT 10", (f"%{q}%", f"%{q}%"))
    if not rows: bot.reply_to(m, "❌"); return
    bot.reply_to(m, "\n".join(f"📄 {r['title']}" for r in rows), parse_mode="Markdown")

@bot.callback_query_handler(func=lambda c: c.data == "l:upload")
def cb_l_upload(call):
    if not is_admin(call.from_user.id): return
    bot.send_message(call.message.chat.id, "فایل یا متن بفرست (برای فایل، کپشن: `عنوان | برچسب‌ها`):")
    bot.register_next_step_handler(call.message, _ex_lib_up)
    bot.answer_callback_query(call.id)

def _ex_lib_up(m):
    if not is_admin(m.from_user.id): return
    try:
        if m.document:
            fname = m.document.file_name or "file"
            fp = os.path.join(LIB_DIR, f"{int(time.time())}_{fname}")
            data = bot.download_file(bot.get_file(m.document.file_id).file_path)
            with open(fp, "wb") as f: f.write(data)
            title, tags = fname, ""
            if m.caption and "|" in m.caption:
                title, tags = [x.strip() for x in m.caption.split("|", 1)]
            db("INSERT INTO library(title,content,file_type,file_path,uploaded_by,uploaded_at,tags) VALUES (?,?,?,?,?,?,?)",
               (title, "", m.document.mime_type, fp, m.from_user.id, datetime.now().isoformat(), tags))
            bot.reply_to(m, "✅ آپلود شد")
        elif m.text:
            title, tags, content = "متن", "", m.text
            for line in m.text.split("\n"):
                if line.startswith("عنوان:"): title = line.split(":",1)[1].strip()
                elif line.startswith("برچسب:"): tags = line.split(":",1)[1].strip()
            db("INSERT INTO library(title,content,file_type,uploaded_by,uploaded_at,tags) VALUES (?,?,?,?,?,?)",
               (title, content, "text", m.from_user.id, datetime.now().isoformat(), tags))
            bot.reply_to(m, f"✅ `{title}` ذخیره شد")
    except Exception as e: bot.reply_to(m, f"❌ {e}")

# ═══ DEEPEYE / WHISPER ═══
@bot.callback_query_handler(func=lambda c: c.data == "de:menu")
def cb_de(call):
    kb = InlineKeyboardMarkup().add(InlineKeyboardButton("📤 فایل", callback_data="de:up"), InlineKeyboardButton("🔙", callback_data="m:tools"))
    try: bot.edit_message_text("👁 **DeepEye**", call.message.chat.id, call.message.message_id, reply_markup=kb)
    except: pass
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data == "de:up")
def cb_de_up(call):
    bot.send_message(call.message.chat.id, "فایل:")
    bot.register_next_step_handler(call.message, _ex_de)
    bot.answer_callback_query(call.id)

def _ex_de(m):
    if not m.document and not m.photo: return
    try:
        fid = m.document.file_id if m.document else m.photo[-1].file_id
        fn = m.document.file_name if m.document else "photo.jpg"
        data = bot.download_file(bot.get_file(fid).file_path)
    except Exception as e: bot.reply_to(m, f"❌ {e}"); return
    text = ""
    ext = os.path.splitext(fn)[1].lower()
    try:
        if ext == ".pdf" and PyPDF2:
            for p in PyPDF2.PdfReader(io.BytesIO(data)).pages: text += (p.extract_text() or "") + "\n"
        elif ext in (".txt",".json",".csv",".md",".py",".js",".html"): text = data.decode("utf-8", errors="ignore")
    except: pass
    hashes = {"MD5": hashlib.md5(data).hexdigest(), "SHA1": hashlib.sha1(data).hexdigest(), "SHA256": hashlib.sha256(data).hexdigest()}
    sens = []
    for label, pat in [("کد ملی", r'\b\d{10}\b'), ("کارت", r'\b(?:6037|6104|6273|5022)\d{12}\b'), ("موبایل", r'\b(?:0|98)?9\d{9}\b'), ("API Key", r'sk-[A-Za-z0-9_-]{20,}'), ("JWT", r'eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+'), ("Email", r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}')]:
        mm = re.findall(pat, text, re.I)
        if mm: sens.append(f"{label}: {', '.join(list(set(mm))[:3])}")
    ai_out = ai_ask(f"خلاصه ۲ خط + نوع + سطح خطر:\n{text[:1500]}", max_tokens=200) if text else "—"
    txt = f"👁 **{fn}**\n📦 {hb(len(data))}\n\n🔑 {hashes['SHA256'][:32]}\n"
    if sens: txt += "\n⚠️ حساس:\n" + "\n".join(sens) + "\n"
    if ai_out: txt += f"\n🧠 {ai_out[:500]}"
    bot.reply_to(m, txt, parse_mode="Markdown")

@bot.callback_query_handler(func=lambda c: c.data == "w:menu")
def cb_w(call):
    kb = InlineKeyboardMarkup(row_width=2).add(
        InlineKeyboardButton("📝 متن", callback_data="w:text"),
        InlineKeyboardButton("📸 عکس", callback_data="w:img"),
        InlineKeyboardButton("🔙", callback_data="m:tools"))
    try: bot.edit_message_text("🔍 **WhisperTrace**", call.message.chat.id, call.message.message_id, reply_markup=kb)
    except: pass
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data == "w:text")
def cb_w_text(call):
    bot.send_message(call.message.chat.id, "متن:")
    bot.register_next_step_handler(call.message, _ex_w_text)
    bot.answer_callback_query(call.id)

def _ex_w_text(m):
    if not m.text: return
    t = m.text
    words = re.findall(r'\w+', t); sents = [s for s in re.split(r'[.!?…]+', t) if s.strip()]
    styl = {"chars": len(t), "words": len(words), "uniq": len(set(w.lower() for w in words)), "avg": sum(len(s.split()) for s in sents)/max(1, len(sents))}
    prof = ai_ask(f"تحلیل روانشناختی (شخصیت/وضعیت):\n{t[:1200]}", max_tokens=300)
    txt = f"🔍 **Stylometry:**\n{styl['chars']} char | {styl['words']} word | {styl['uniq']} unique | {styl['avg']:.1f} avg\n\n🧠 **Profile:**\n{prof or '—'}"
    bot.reply_to(m, txt, parse_mode="Markdown")

@bot.callback_query_handler(func=lambda c: c.data == "w:img")
def cb_w_img(call):
    bot.send_message(call.message.chat.id, "تصویر:")
    bot.register_next_step_handler(call.message, _ex_w_img)
    bot.answer_callback_query(call.id)

def _ex_w_img(m):
    if not m.photo: return
    data = bot.download_file(bot.get_file(m.photo[-1].file_id).file_path)
    meta = {}
    if Image:
        try:
            img = Image.open(io.BytesIO(data)); ex = img._getexif()
            if ex:
                for tid, v in ex.items():
                    tag = ExifTags.TAGS.get(tid, tid)
                    if tag in ("DateTime","Make","Model","Software"): meta[tag] = str(v)
        except: pass
    bot.reply_to(m, "📋 Metadata:\n" + ("\n".join(f"• {k}: {v}" for k,v in meta.items()) if meta else "—"), parse_mode="Markdown")

# ═══ CAPSULES ═══
@bot.callback_query_handler(func=lambda c: c.data == "cap:menu")
def cb_cap(call):
    rows = db("SELECT * FROM capsules WHERE user_id=? AND sent=0 ORDER BY send_at LIMIT 20", (call.from_user.id,))
    txt = "⏰ **کپسول‌های زمان**\n\n" + ("\n".join(f"`#{r['id']}` {r['send_at']} {r['text'][:30]}" for r in rows) if rows else "خالی") + "\n\nبرای ساخت جدید 👇"
    kb = InlineKeyboardMarkup().add(InlineKeyboardButton("➕ جدید", callback_data="cap:new"), InlineKeyboardButton("🔙", callback_data="m:back"))
    try: bot.edit_message_text(txt, call.message.chat.id, call.message.message_id, reply_markup=kb, parse_mode="Markdown")
    except: pass
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data == "cap:new")
def cb_cap_new(call):
    bot.send_message(call.message.chat.id, "فرمت: `YYYY-MM-DDTHH:MM | متن`\nمثال: `2026-01-01T00:00 | سال نو مبارک`", parse_mode="Markdown")
    bot.register_next_step_handler(call.message, _ex_cap)
    bot.answer_callback_query(call.id)

def _ex_cap(m):
    if not m.text or "|" not in m.text: bot.reply_to(m, "❌ فرمت"); return
    when, txt = [x.strip() for x in m.text.split("|", 1)]
    try: datetime.fromisoformat(when)
    except: bot.reply_to(m, "❌ تاریخ"); return
    cid = db("INSERT INTO capsules(user_id,chat_id,text,send_at,created_at) VALUES (?,?,?,?,?)", (m.from_user.id, m.chat.id, txt, when, datetime.now().isoformat()))
    bot.reply_to(m, f"✅ #{cid} ثبت شد برای {when}")

def _cap_loop():
    while not SHUTDOWN.is_set():
        try:
            for r in db("SELECT * FROM capsules WHERE sent=0 AND send_at<=?", (datetime.now().isoformat(),)):
                try: bot.send_message(r["chat_id"], f"⏰ **کپسول:**\n\n{r['text']}", parse_mode="Markdown"); db("UPDATE capsules SET sent=1 WHERE id=?", (r["id"],))
                except: pass
        except: pass
        SHUTDOWN.wait(30)

# ═══ SELF PANEL ═══
@bot.callback_query_handler(func=lambda c: c.data == "self:panel")
def cb_self(call):
    if not is_admin(call.from_user.id): return
    s = SELF.status()
    kb = InlineKeyboardMarkup(row_width=2).add(
        InlineKeyboardButton("🟢 Toggle", callback_data="self:toggle"),
        InlineKeyboardButton("🔑 Login", callback_data="self:login"),
        InlineKeyboardButton("📋 Rules", callback_data="self:rules"),
        InlineKeyboardButton("⚔️ Enemies", callback_data="self:enemies"),
        InlineKeyboardButton("🔇 Mutes", callback_data="self:mutes"),
        InlineKeyboardButton("🔐 Sessions", callback_data="self:sessions"),
        InlineKeyboardButton("🏠 خانه", callback_data="m:back"))
    txt = f"🧿 **Self**\n\nReady: {'✅' if s['ready'] else '❌'}\nEnabled: {'🟢' if s['enabled'] else '🔴'}\nAcc: @{s['me'] or '—'}\nRules: {s['rules']} | Enemies: {s['enemies']} | Mutes: {s['mutes']}"
    try: bot.edit_message_text(txt, call.message.chat.id, call.message.message_id, reply_markup=kb, parse_mode="Markdown")
    except: pass
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data == "self:toggle")
def cb_self_tog(call):
    cur = "1" if SELF.status()["enabled"] else "0"
    self_set("enabled", "0" if cur=="1" else "1")
    bot.answer_callback_query(call.id, "✅")

@bot.callback_query_handler(func=lambda c: c.data == "self:login")
def cb_self_login(call):
    if not is_admin(call.from_user.id): return
    bot.send_message(call.message.chat.id, "📱 شماره با + (مثل +98912...):")
    bot.register_next_step_handler(call.message, _ex_login)
    bot.answer_callback_query(call.id)

def _ex_login(m):
    phone = (m.text or "").strip()
    if not phone.startswith("+"): bot.reply_to(m, "❌ با +"); return
    bot.reply_to(m, "⏳")
    fut = SELF.submit(SELF.login(phone, m.from_user.id))
    def _d(f):
        try: txt, _ = f.result(timeout=240)
        except Exception as e: txt = f"❌ {e}"
        bot.send_message(m.chat.id, txt)
    threading.Thread(target=_d, args=(fut,), daemon=True).start()

@bot.callback_query_handler(func=lambda c: c.data == "self:rules")
def cb_self_rules(call):
    rows = db("SELECT * FROM rules ORDER BY id DESC LIMIT 20", path=SELF_DB)
    txt = "📋 **Rules:**\n\n" + ("\n".join(f"`#{r['id']}` {r['pattern']} → {r['reply'][:30]}" for r in rows) if rows else "خالی")
    kb = InlineKeyboardMarkup().add(InlineKeyboardButton("➕ افزودن", callback_data="self:radd"), InlineKeyboardButton("🔙", callback_data="self:panel"))
    try: bot.edit_message_text(txt, call.message.chat.id, call.message.message_id, reply_markup=kb, parse_mode="Markdown")
    except: pass
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data == "self:radd")
def cb_self_radd(call):
    bot.send_message(call.message.chat.id, "فرمت: `کلمه | پاسخ`")
    bot.register_next_step_handler(call.message, _ex_radd)
    bot.answer_callback_query(call.id)

def _ex_radd(m):
    if not m.text or "|" not in m.text: return
    kw, rp = [x.strip() for x in m.text.split("|", 1)]
    rid = db("INSERT INTO rules(pattern,reply,created_at) VALUES (?,?,?)", (kw, rp, datetime.now().isoformat()), path=SELF_DB)
    bot.reply_to(m, f"✅ #{rid}")

@bot.callback_query_handler(func=lambda c: c.data == "self:enemies")
def cb_self_en(call):
    rows = db("SELECT * FROM enemies LIMIT 30", path=SELF_DB)
    txt = "⚔️ **Enemies:**\n" + ("\n".join(f"`{r['user_id']}`" for r in rows) if rows else "خالی")
    try: bot.edit_message_text(txt, call.message.chat.id, call.message.message_id, reply_markup=InlineKeyboardMarkup().add(InlineKeyboardButton("🔙", callback_data="self:panel")), parse_mode="Markdown")
    except: pass
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data == "self:mutes")
def cb_self_mut(call):
    rows = db("SELECT * FROM mutes LIMIT 30", path=SELF_DB)
    txt = "🔇 **Mutes:**\n" + ("\n".join(f"`{r['user_id']}`" for r in rows) if rows else "خالی")
    try: bot.edit_message_text(txt, call.message.chat.id, call.message.message_id, reply_markup=InlineKeyboardMarkup().add(InlineKeyboardButton("🔙", callback_data="self:panel")), parse_mode="Markdown")
    except: pass
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data == "self:sessions")
def cb_self_ses(call):
    bot.answer_callback_query(call.id, "⏳")
    SELF.panel_sessions(call.message.chat.id)

# ═══ BUSINESS ═══
@bot.callback_query_handler(func=lambda c: c.data == "biz:panel")
def cb_biz(call):
    if not is_admin(call.from_user.id): return
    kb = InlineKeyboardMarkup(row_width=2).add(
        InlineKeyboardButton("🟢 Toggle", callback_data="biz:toggle"),
        InlineKeyboardButton("🔗 Conns", callback_data="biz:conns"),
        InlineKeyboardButton("🏠 خانه", callback_data="m:back"))
    txt = f"💼 **Business**\n\nوضعیت: {'🟢' if biz_on() else '🔴'}\nاتصال: {len(BIZ)}"
    try: bot.edit_message_text(txt, call.message.chat.id, call.message.message_id, reply_markup=kb, parse_mode="Markdown")
    except: pass
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data == "biz:toggle")
def cb_biz_tog(call):
    cur = "1" if biz_on() else "0"; db_set("business_enabled", "0" if cur=="1" else "1")
    bot.answer_callback_query(call.id, "✅")

@bot.callback_query_handler(func=lambda c: c.data == "biz:conns")
def cb_biz_conns(call):
    txt = "🔗 **اتصال‌ها:**\n\n" + ("\n".join(f"🟢 @{i['un'] or i['uid']}" for i in BIZ.values()) if BIZ else "خالی")
    try: bot.edit_message_text(txt, call.message.chat.id, call.message.message_id, reply_markup=InlineKeyboardMarkup().add(InlineKeyboardButton("🔙", callback_data="biz:panel")), parse_mode="Markdown")
    except: pass
    bot.answer_callback_query(call.id)

# ═══ ADMIN ═══
@bot.callback_query_handler(func=lambda c: c.data == "adm:panel")
def cb_adm(call):
    if not is_admin(call.from_user.id): return
    u = db1("SELECT COUNT(*) c FROM users")["c"]; t = db1("SELECT COUNT(*) c FROM tickets WHERE status='open'")["c"]
    txt = f"👑 **مدیریت**\n\n👥 {u} کاربر\n🎫 {t} تیکت باز\n⏱ {ht(time.time()-START_TIME)}"
    kb = InlineKeyboardMarkup(row_width=2).add(
        InlineKeyboardButton("📢 Broadcast", callback_data="adm:bc"),
        InlineKeyboardButton("🎫 Tickets", callback_data="adm:tickets"),
        InlineKeyboardButton("🩺 Doctor", callback_data="adm:doc"),
        InlineKeyboardButton("🏠 خانه", callback_data="m:back"))
    try: bot.edit_message_text(txt, call.message.chat.id, call.message.message_id, reply_markup=kb, parse_mode="Markdown")
    except: pass
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data == "adm:tickets")
def cb_adm_t(call):
    rows = db("SELECT * FROM tickets WHERE status='open' LIMIT 20")
    txt = "🎫 **تیکت‌ها:**\n" + ("\n".join(f"#{r['id']} `{r['user_id']}` {r['message'][:40]}" for r in rows) if rows else "خالی")
    try: bot.edit_message_text(txt, call.message.chat.id, call.message.message_id, reply_markup=InlineKeyboardMarkup().add(InlineKeyboardButton("🔙", callback_data="adm:panel")), parse_mode="Markdown")
    except: pass
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data == "adm:bc")
def cb_adm_bc(call):
    bot.send_message(call.message.chat.id, "متن broadcast:")
    bot.register_next_step_handler(call.message, lambda m: _ex_bc(m))
    bot.answer_callback_query(call.id)

def _ex_bc(m):
    if not m.text: return
    ok = 0
    for u in db("SELECT chat_id FROM users"):
        try: bot.send_message(u["chat_id"], m.text); ok += 1; time.sleep(0.05)
        except: pass
    bot.reply_to(m, f"✅ {ok}")

@bot.callback_query_handler(func=lambda c: c.data == "adm:doc")
def cb_adm_doc(call):
    checks = [f"AI: {len([p for p in AI.status_all() if p['icon']=='🟢'])}/{len(AI.providers)}",
              f"Self: {'✅' if SELF.ready else '❌'}",
              f"Biz: {len(BIZ)}", f"Uptime: {ht(time.time()-START_TIME)}"]
    bot.answer_callback_query(call.id, " | ".join(checks), show_alert=True)

# ═══ NET ═══
@bot.callback_query_handler(func=lambda c: c.data == "net:scan")
def cb_net_scan(call):
    bot.send_message(call.message.chat.id, "دامنه یا IP:")
    bot.register_next_step_handler(call.message, _ex_net_scan)
    bot.answer_callback_query(call.id)

def _ex_net_scan(m):
    if not m.text: return
    t = clean_t(m.text)
    try:
        ips = [a["data"] for a in HTTP.get(f"https://dns.google/resolve?name={t}&type=A", timeout=5).json().get("Answer",[]) if a.get("type")==1]
    except: ips = []
    if not ips: bot.reply_to(m, "❌"); return
    bot.reply_to(m, f"🌐 {t}\n" + "\n".join(f"• `{ip}`" for ip in ips), parse_mode="Markdown")

@bot.callback_query_handler(func=lambda c: c.data == "net:dns")
def cb_net_dns(call):
    bot.send_message(call.message.chat.id, "دامنه:")
    bot.register_next_step_handler(call.message, lambda m: _ex_pentest(m, "dns"))
    bot.answer_callback_query(call.id)

# ═══ AUTO CLEANUP ═══
def _cleanup_loop():
    while not SHUTDOWN.is_set():
        try:
            db("DELETE FROM ai_cache WHERE created_at < ?", (time.time()-3600,))
            db("DELETE FROM msg_history WHERE created_at < ?", ((datetime.now()-timedelta(days=7)).isoformat(),))
        except: pass
        SHUTDOWN.wait(3600)

# ═══ POLLING / WEBHOOK ═══
def run_polling():
    try: bot.delete_webhook(drop_pending_updates=True)
    except: pass
    bot.infinity_polling(timeout=30, long_polling_timeout=25,
                         allowed_updates=["message","callback_query","edited_message","business_connection","business_message"])

def shutdown_handler(sig=None, fr=None):
    logger.info("⏹ shutting down..."); SHUTDOWN.set()
    try: bot.stop_polling()
    except: pass
    sys.exit(0)

if __name__ == "__main__":
    logger.info("🚀 MR_SIAVASH ELITE v8.0 starting...")
    signal.signal(signal.SIGINT, shutdown_handler)
    try: signal.signal(signal.SIGTERM, shutdown_handler)
    except: pass
    atexit.register(shutdown_handler)
    threading.Thread(target=_cap_loop, daemon=True).start()
    threading.Thread(target=_cleanup_loop, daemon=True).start()
    # Load plugins
    plugin_dir = os.path.join(BASE, "data", "plugins")
    if os.path.isdir(plugin_dir):
        for fn in os.listdir(plugin_dir):
            if fn.endswith(".py") and not fn.startswith("_"):
                try:
                    spec = importlib.util.spec_from_file_location(fn[:-3], os.path.join(plugin_dir, fn))
                    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
                    if hasattr(mod, "register"): mod.register(bot, db, ai_ask); logger.info(f"🔌 {fn}")
                except Exception as e: logger.warning(f"plugin {fn}: {e}")
    if WEBHOOK_URL:
        logger.info(f"webhook: {WEBHOOK_URL}")
        try: bot.set_webhook(url=f"{WEBHOOK_URL}/webhook/{TOKEN}", secret_token=WEBHOOK_SECRET)
        except: pass
    run_polling()
