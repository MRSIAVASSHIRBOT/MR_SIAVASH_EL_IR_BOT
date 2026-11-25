# -*- coding: utf-8 -*-
# ai_router.py v2 — Multi-provider with stats, history, per-chat override

import os, json, time, threading, requests, logging
from dataclasses import dataclass, asdict, field
from collections import defaultdict, deque
from typing import Optional

logger = logging.getLogger("airouter")

@dataclass
class Provider:
    name: str
    kind: str
    base_url: str
    model: str
    api_key: str = ""
    enabled: bool = True
    priority: int = 50
    timeout: int = 30
    max_tokens: int = 512
    temperature: float = 0.7
    extra_headers: dict = field(default_factory=dict)
    extra_body: dict = field(default_factory=dict)


class AIRouter:
    def __init__(self, config_path="data/ai_providers.json",
                 override_path="data/ai_overrides.json",
                 http_session=None):
        self.config_path = config_path
        self.override_path = override_path
        self.http = http_session or requests.Session()
        self.providers = []
        self.overrides = {}      # chat_id -> provider_name
        self.stats = defaultdict(lambda: {"calls":0,"success":0,"fail":0,"total_ms":0,"last_error":""})
        self.history = deque(maxlen=50)
        self.health = {}
        self.lock = threading.Lock()
        self._load()

    # ─── persistence ───────────────────────────────
    def _load(self):
        os.makedirs(os.path.dirname(self.config_path) or ".", exist_ok=True)
        if os.path.exists(self.config_path):
            try:
                with open(self.config_path, encoding="utf-8") as f:
                    self.providers = [Provider(**p) for p in json.load(f).get("providers", [])]
            except Exception as e:
                logger.warning(f"load cfg: {e}")
        if not self.providers:
            self.providers = self._defaults()
            self._save()
        if os.path.exists(self.override_path):
            try:
                with open(self.override_path, encoding="utf-8") as f:
                    self.overrides = {int(k): v for k, v in json.load(f).items()}
            except Exception: pass

    def _save(self):
        with open(self.config_path, "w", encoding="utf-8") as f:
            json.dump({"providers":[asdict(p) for p in self.providers]}, f, indent=2, ensure_ascii=False)

    def _save_overrides(self):
        with open(self.override_path, "w", encoding="utf-8") as f:
            json.dump({str(k):v for k,v in self.overrides.items()}, f, indent=2, ensure_ascii=False)

    def _defaults(self):
        env = os.environ.get
        return [
            Provider("ollama","ollama","http://localhost:11434","llama3.2",priority=10),
            Provider("lmstudio","openai","http://localhost:1234/v1","local-model",priority=20),
            Provider("llamacpp","openai","http://localhost:8080/v1","local-model",priority=30),
            Provider("groq","openai","https://api.groq.com/openai/v1",
                     "llama-3.1-70b-versatile",env("GROQ_API_KEY",""),priority=40),
            Provider("openrouter","openai","https://openrouter.ai/api/v1",
                     "meta-llama/llama-3.1-8b-instruct:free",env("OPENROUTER_API_KEY",""),priority=50),
            Provider("together","openai","https://api.together.xyz/v1",
                     "meta-llama/Llama-3.3-70B-Instruct-Turbo",env("TOGETHER_API_KEY",""),priority=60),
            Provider("huggingface","huggingface","https://api-inference.huggingface.co",
                     "meta-llama/Meta-Llama-3-8B-Instruct",env("HUGGINGFACE_API_KEY",""),priority=70),
            Provider("pollinations","pollinations","https://text.pollinations.ai","openai",priority=90),
        ]

    # ─── crud ───────────────────────────────────────
    def add(self, p):
        with self.lock:
            self.providers = [x for x in self.providers if x.name != p.name]
            self.providers.append(p)
            self._save()
    def remove(self, name):
        with self.lock:
            self.providers = [x for x in self.providers if x.name != name]
            self._save()
    def get(self, name):
        for p in self.providers:
            if p.name == name: return p
        return None
    def all_sorted(self):
        return sorted(self.providers, key=lambda x: x.priority)

    # ─── overrides ─────────────────────────────────
    def set_override(self, chat_id, name):
        if name is None: self.overrides.pop(chat_id, None)
        else: self.overrides[chat_id] = name
        self._save_overrides()
    def get_override(self, chat_id):
        return self.overrides.get(chat_id)

    # ─── detection ─────────────────────────────────
    def detect_local(self):
        found = []
        for p in self.providers:
            if not p.base_url.startswith(("http://localhost","http://127.0.0.1","http://0.0.0.0")):
                continue
            try:
                url = f"{p.base_url.rstrip('/')}/api/tags" if p.kind=="ollama" else f"{p.base_url.rstrip('/')}/models"
                r = self.http.get(url, timeout=2)
                ok = r.status_code in (200,401)
            except Exception: ok = False
            self.health[p.name] = {"ok": ok, "last_try": time.time()}
            if ok: found.append(p.name)
        return found

    def _available(self, chat_id=None):
        if chat_id and self.overrides.get(chat_id):
            pref = self.get(self.overrides[chat_id])
            if pref and pref.enabled: return [pref]
        now = time.time()
        out = []
        for p in self.providers:
            if not p.enabled: continue
            h = self.health.get(p.name, {})
            if h.get("ok") is False and now - h.get("last_try",0) < 60: continue
            out.append(p)
        return sorted(out, key=lambda x: x.priority)

    # ─── calls ─────────────────────────────────────
    def _call_openai(self, p, prompt, system):
        headers = {"Content-Type": "application/json"}
        if p.api_key: headers["Authorization"] = f"Bearer {p.api_key}"
        headers.update(p.extra_headers)
        msgs = ([{"role":"system","content":system}] if system else []) + [{"role":"user","content":prompt}]
        body = {"model":p.model,"messages":msgs,"temperature":p.temperature,
                "max_tokens":p.max_tokens,"stream":False}
        body.update(p.extra_body)
        r = self.http.post(f"{p.base_url.rstrip('/')}/chat/completions", json=body, headers=headers, timeout=p.timeout)
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"]

    def _call_ollama(self, p, prompt, system):
        msgs = ([{"role":"system","content":system}] if system else []) + [{"role":"user","content":prompt}]
        body = {"model":p.model,"messages":msgs,"stream":False,
                "options":{"temperature":p.temperature,"num_predict":p.max_tokens}}
        r = self.http.post(f"{p.base_url.rstrip('/')}/api/chat", json=body, timeout=p.timeout)
        r.raise_for_status()
        return r.json()["message"]["content"]

    def _call_pollinations(self, p, prompt, system):
        import urllib.parse
        full = f"{system}\n\n{prompt}" if system else prompt
        url = f"{p.base_url.rstrip('/')}/{urllib.parse.quote(full)}"
        r = self.http.get(url, params={"model":p.model or "openai"}, timeout=p.timeout)
        r.raise_for_status()
        return r.text

    def _call_huggingface(self, p, prompt, system):
        headers = {"Content-Type":"application/json"}
        if p.api_key: headers["Authorization"] = f"Bearer {p.api_key}"
        full = f"{system}\n\n{prompt}" if system else prompt
        body = {"inputs":full,"parameters":{"max_new_tokens":p.max_tokens,
                "temperature":p.temperature,"return_full_text":False}}
        r = self.http.post(f"{p.base_url.rstrip('/')}/models/{p.model}", json=body, headers=headers, timeout=p.timeout)
        r.raise_for_status()
        data = r.json()
        if isinstance(data, list) and data: return data[0].get("generated_text","")
        return str(data)

    def _call(self, p, prompt, system):
        return {"openai":self._call_openai,"ollama":self._call_ollama,
                "pollinations":self._call_pollinations,"huggingface":self._call_huggingface}[p.kind](p, prompt, system)

    # ─── ask with stats + history ──────────────────
    def ask(self, prompt, system=None, chat_id=None):
        chain = self._available(chat_id)
        last_fail = None
        for p in chain:
            t0 = time.time()
            try:
                out = self._call(p, prompt, system)
                ms = int((time.time()-t0)*1000)
                if out and out.strip():
                    s = self.stats[p.name]
                    s["calls"] += 1; s["success"] += 1; s["total_ms"] += ms
                    self.health[p.name] = {"ok": True, "last_try": time.time()}
                    if last_fail:
                        self.history.append({"from":last_fail,"to":p.name,
                                             "reason":"fallback","ts":time.time()})
                    return out.strip(), p.name
            except Exception as e:
                ms = int((time.time()-t0)*1000)
                s = self.stats[p.name]
                s["calls"] += 1; s["fail"] += 1; s["total_ms"] += ms
                s["last_error"] = str(e)[:120]
                self.health[p.name] = {"ok": False, "last_try": time.time(), "error": str(e)[:120]}
                self.history.append({"from":p.name,"to":None,"reason":str(e)[:60],"ts":time.time()})
                last_fail = p.name
                logger.info(f"[{p.name}] fail: {str(e)[:80]}")
        return None, None

    def test(self, name):
        p = self.get(name)
        if not p: return False, "پیدا نشد"
        try:
            t0 = time.time()
            out = self._call(p, "Say OK.", None)
            ms = int((time.time()-t0)*1000)
            self.health[p.name] = {"ok": True, "last_try": time.time()}
            return True, f"{ms}ms | {(out or '')[:60]}"
        except Exception as e:
            self.health[p.name] = {"ok": False, "last_try": time.time(), "error": str(e)[:120]}
            return False, str(e)[:200]

    # ─── reporting ─────────────────────────────────
    def status_all(self):
        out = []
        for p in self.all_sorted():
            h = self.health.get(p.name, {})
            ok = h.get("ok")
            icon = "🟢" if ok else ("🔴" if ok is False else "⚪")
            key_icon = "🔑" if p.api_key else ("🆓" if p.kind=="pollinations" else ("🏠" if "localhost" in p.base_url or "127.0.0.1" in p.base_url else "🔓"))
            out.append({"name":p.name,"kind":p.kind,"model":p.model,
                        "priority":p.priority,"enabled":p.enabled,
                        "icon":icon,"key":key_icon,"health":h})
        return out

    def stats_summary(self):
        total_calls = sum(s["calls"] for s in self.stats.values())
        total_ok = sum(s["success"] for s in self.stats.values())
        total_ms = sum(s["total_ms"] for s in self.stats.values())
        avg = (total_ms/total_ok/1000) if total_ok else 0
        return {"calls":total_calls,"success":total_ok,"avg_sec":round(avg,2),
                "per_provider":dict(self.stats),"history":list(self.history)[-10:]}

    def reset_stats(self):
        self.stats.clear(); self.history.clear()

    def export_config(self):
        return {"providers":[asdict(p) for p in self.providers],
                "overrides":{str(k):v for k,v in self.overrides.items()}}

    def import_config(self, data):
        try:
            self.providers = [Provider(**p) for p in data.get("providers", [])]
            self.overrides = {int(k):v for k,v in data.get("overrides", {}).items()}
            self._save(); self._save_overrides()
            return True
        except Exception as e:
            logger.error(f"import: {e}"); return False
