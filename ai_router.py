"""Multi-provider AI routing with validation, safe exports and per-request settings."""

from __future__ import annotations

import json
import logging
import math
import os
import re
import threading
import time
from collections import defaultdict, deque
from dataclasses import asdict, dataclass, field, replace
from typing import Any
from urllib.parse import urlsplit

import requests

from adapters.credentials import ProviderCredentialStore

logger = logging.getLogger("airouter")

_PROVIDER_KINDS = frozenset({"openai", "ollama", "pollinations", "huggingface"})
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_HEADER_RE = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]{1,64}$")
_RESERVED_HEADERS = frozenset({
    "authorization", "proxy-authorization", "host", "content-length",
    "connection", "transfer-encoding", "cookie", "set-cookie",
})
_RESERVED_BODY_KEYS = frozenset({"model", "messages", "inputs", "prompt", "stream", "max_tokens", "temperature"})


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
    extra_headers: dict[str, str] = field(default_factory=dict)
    extra_body: dict[str, Any] = field(default_factory=dict)


def validate_provider(provider: Provider) -> Provider:
    """Validate a provider before it can be persisted or used for outbound calls."""
    if not isinstance(provider, Provider):
        raise TypeError("provider must be a Provider instance")
    if not isinstance(provider.name, str) or not _NAME_RE.fullmatch(provider.name):
        raise ValueError("provider name must be 1-64 safe characters")
    if provider.kind not in _PROVIDER_KINDS:
        raise ValueError("unsupported provider kind")
    if not isinstance(provider.model, str) or not provider.model.strip() or len(provider.model) > 256:
        raise ValueError("provider model must be 1-256 characters")
    if not isinstance(provider.base_url, str) or len(provider.base_url) > 2048:
        raise ValueError("provider base URL is invalid")
    parsed = urlsplit(provider.base_url)
    if parsed.scheme not in {"https", "http"} or not parsed.hostname:
        raise ValueError("provider URL must use HTTPS or loopback HTTP")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("provider URL cannot contain credentials, query, or fragment")
    host = parsed.hostname.lower().rstrip(".")
    if parsed.scheme == "http" and host not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("unencrypted HTTP is allowed only for loopback providers")
    if not isinstance(provider.api_key, str) or len(provider.api_key) > 4096:
        raise TypeError("provider API key must be a string")
    if not isinstance(provider.enabled, bool):
        raise TypeError("provider enabled flag must be boolean")
    for field_name, value, low, high in (
        ("priority", provider.priority, 0, 1000),
        ("timeout", provider.timeout, 1, 120),
        ("max_tokens", provider.max_tokens, 1, 32768),
    ):
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError(f"{field_name} must be an integer")
        if not low <= value <= high:
            raise ValueError(f"{field_name} must be between {low} and {high}")
    if isinstance(provider.temperature, bool) or not isinstance(provider.temperature, (int, float)):
        raise TypeError("temperature must be numeric")
    if not math.isfinite(float(provider.temperature)) or not 0 <= provider.temperature <= 2:
        raise ValueError("temperature must be between 0 and 2")
    if not isinstance(provider.extra_headers, dict) or len(provider.extra_headers) > 32:
        raise ValueError("extra headers must be a mapping with at most 32 entries")
    for key, value in provider.extra_headers.items():
        if (
            not isinstance(key, str)
            or not _HEADER_RE.fullmatch(key)
            or key.lower() in _RESERVED_HEADERS
            or not isinstance(value, str)
            or len(value) > 2048
            or "\r" in value
            or "\n" in value
        ):
            raise ValueError("provider contains an invalid or reserved HTTP header")
    if not isinstance(provider.extra_body, dict) or len(provider.extra_body) > 32:
        raise ValueError("extra body must be a mapping with at most 32 entries")
    if any(not isinstance(key, str) or key in _RESERVED_BODY_KEYS for key in provider.extra_body):
        raise ValueError("extra body cannot override core prompt or generation fields")
    try:
        json.dumps(provider.extra_body, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError):
        raise ValueError("extra body must contain JSON-compatible values") from None
    return provider


class AIRouter:
    def __init__(
        self,
        config_path: str = "data/ai_providers.json",
        override_path: str = "data/ai_overrides.json",
        http_session: Any = None,
        credential_store: Any = None,
    ):
        self.config_path = config_path
        self.override_path = override_path
        self.http = http_session or requests.Session()
        self.credential_store = credential_store or ProviderCredentialStore()
        self.providers: list[Provider] = []
        self.overrides: dict[int, str] = {}
        self.stats = defaultdict(lambda: {"calls": 0, "success": 0, "fail": 0, "total_ms": 0, "last_error": ""})
        self.history = deque(maxlen=50)
        self.health: dict[str, dict[str, Any]] = {}
        self.lock = threading.RLock()
        self._load()

    def _load(self) -> None:
        os.makedirs(os.path.dirname(self.config_path) or ".", exist_ok=True)
        scrub_legacy_credentials = False
        if os.path.exists(self.config_path):
            try:
                with open(self.config_path, encoding="utf-8") as file:
                    raw = json.load(file)
                entries = raw.get("providers", []) if isinstance(raw, dict) else []
                for item in entries:
                    try:
                        if not isinstance(item, dict):
                            continue
                        config = dict(item)
                        legacy_key = config.pop("api_key", "")
                        scrub_legacy_credentials = scrub_legacy_credentials or bool(legacy_key)
                        config.pop("api_key_configured", None)
                        name = config.get("name", "")
                        provider = validate_provider(
                            Provider(**config, api_key=self._load_provider_credential(name))
                        )
                        self.providers.append(provider)
                        if legacy_key:
                            logger.warning(
                                "Ignoring legacy plaintext API key for provider %s; configure it again using the OS keyring or environment",
                                provider.name,
                            )
                    except (TypeError, ValueError) as error:
                        logger.warning("Skipping invalid provider configuration (%s)", type(error).__name__)
            except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError) as error:
                logger.warning("Could not load provider configuration (%s)", type(error).__name__)
        if not self.providers:
            self.providers = self._defaults()
            self._save()
        elif scrub_legacy_credentials:
            # Remove historical plaintext values from disk; never migrate them automatically.
            self._save()
        if os.path.exists(self.override_path):
            try:
                with open(self.override_path, encoding="utf-8") as file:
                    raw_overrides = json.load(file)
                if isinstance(raw_overrides, dict):
                    self.overrides = {
                        int(key): value for key, value in raw_overrides.items()
                        if str(key).isdigit() and int(key) > 0
                        and isinstance(value, str) and self.get(value) is not None
                    }
            except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError):
                logger.warning("Could not load provider overrides; starting without overrides")

    def _load_provider_credential(self, provider_name: str) -> str:
        env_name = f"AI_PROVIDER_{re.sub(r'[^A-Za-z0-9]', '_', provider_name).upper()}_API_KEY"
        legacy_names = {
            "groq": "GROQ_API_KEY",
            "openrouter": "OPENROUTER_API_KEY",
            "together": "TOGETHER_API_KEY",
            "huggingface": "HUGGINGFACE_API_KEY",
        }
        environment_key = os.environ.get(env_name) or os.environ.get(legacy_names.get(provider_name.lower(), ""), "")
        if environment_key:
            return environment_key
        return self.credential_store.get(provider_name) or ""

    def _save(self) -> None:
        providers = []
        for provider in self.providers:
            item = asdict(provider)
            item.pop("api_key", None)
            item["api_key_configured"] = bool(provider.api_key)
            providers.append(item)
        payload = {"providers": providers}
        with open(self.config_path, "w", encoding="utf-8") as file:
            json.dump(payload, file, indent=2, ensure_ascii=False)

    def _save_overrides(self) -> None:
        with open(self.override_path, "w", encoding="utf-8") as file:
            json.dump({str(key): value for key, value in self.overrides.items()}, file, indent=2, ensure_ascii=False)

    @staticmethod
    def _defaults() -> list[Provider]:
        env = os.environ.get
        return [
            Provider("ollama", "ollama", "http://localhost:11434", "llama3.2", priority=10),
            Provider("lmstudio", "openai", "http://localhost:1234/v1", "local-model", priority=20),
            Provider("llamacpp", "openai", "http://localhost:8080/v1", "local-model", priority=30),
            Provider("groq", "openai", "https://api.groq.com/openai/v1", "llama-3.1-70b-versatile", env("GROQ_API_KEY", ""), priority=40),
            Provider("openrouter", "openai", "https://openrouter.ai/api/v1", "meta-llama/llama-3.1-8b-instruct:free", env("OPENROUTER_API_KEY", ""), priority=50),
            Provider("together", "openai", "https://api.together.xyz/v1", "meta-llama/Llama-3.3-70B-Instruct-Turbo", env("TOGETHER_API_KEY", ""), priority=60),
            Provider("huggingface", "huggingface", "https://api-inference.huggingface.co", "meta-llama/Meta-Llama-3-8B-Instruct", env("HUGGINGFACE_API_KEY", ""), priority=70),
            Provider("pollinations", "pollinations", "https://text.pollinations.ai", "openai", priority=90),
        ]

    def add(self, provider: Provider) -> None:
        validate_provider(provider)
        environment_key = self._load_provider_credential(provider.name)
        if provider.api_key and provider.api_key != environment_key:
            self.credential_store.set(provider.name, provider.api_key)
        with self.lock:
            self.providers = [item for item in self.providers if item.name != provider.name]
            if not provider.api_key:
                provider.api_key = environment_key
            self.providers.append(provider)
            self._save()

    def update_provider(self, provider: Provider) -> None:
        """Validate and persist non-secret provider settings without rewriting credentials."""
        validate_provider(provider)
        with self.lock:
            for index, existing in enumerate(self.providers):
                if existing.name == provider.name:
                    if not provider.api_key:
                        provider.api_key = existing.api_key
                    self.providers[index] = provider
                    self._save()
                    return
            raise ValueError("provider does not exist")

    def update_provider_settings(self, name: str, **changes: Any) -> Provider:
        """Atomically update validated non-secret fields while preserving credentials."""
        allowed = {
            "kind", "base_url", "model", "enabled", "priority",
            "timeout", "max_tokens", "temperature", "extra_headers", "extra_body",
        }
        if not changes or set(changes) - allowed:
            raise ValueError("provider update contains unsupported fields")
        with self.lock:
            existing = self.get(name)
            if existing is None:
                raise ValueError("provider does not exist")
            candidate = replace(existing, **changes)
            validate_provider(candidate)
            index = next(i for i, provider in enumerate(self.providers) if provider.name == name)
            self.providers[index] = candidate
            self._save()
            return candidate

    def set_api_key(self, name: str, api_key: str) -> None:
        provider = self.get(name)
        if provider is None:
            raise ValueError("provider does not exist")
        self.credential_store.set(name, api_key)
        provider.api_key = api_key
        self._save()

    def remove_api_key(self, name: str) -> None:
        provider = self.get(name)
        if provider is None:
            raise ValueError("provider does not exist")
        self.credential_store.delete(name)
        provider.api_key = ""
        self._save()

    def remove(self, name: str) -> None:
        self.credential_store.delete(name)
        with self.lock:
            self.providers = [item for item in self.providers if item.name != name]
            self.overrides = {chat_id: selected for chat_id, selected in self.overrides.items() if selected != name}
            self._save()
            self._save_overrides()

    def get(self, name: str) -> Provider | None:
        return next((provider for provider in self.providers if provider.name == name), None)

    def all_sorted(self) -> list[Provider]:
        return sorted(self.providers, key=lambda provider: provider.priority)

    def set_override(self, chat_id: int, name: str | None) -> None:
        if isinstance(chat_id, bool) or not isinstance(chat_id, int) or chat_id <= 0:
            raise ValueError("chat_id must be a positive integer")
        if name is None:
            self.overrides.pop(chat_id, None)
        else:
            provider = self.get(name)
            if provider is None or not provider.enabled:
                raise ValueError("override provider must exist and be enabled")
            self.overrides[chat_id] = name
        self._save_overrides()

    def get_override(self, chat_id: int) -> str | None:
        return self.overrides.get(chat_id)

    def detect_local(self) -> list[str]:
        found = []
        for provider in self.providers:
            host = urlsplit(provider.base_url).hostname
            if host not in {"localhost", "127.0.0.1", "::1"}:
                continue
            try:
                url = f"{provider.base_url.rstrip('/')}/api/tags" if provider.kind == "ollama" else f"{provider.base_url.rstrip('/')}/models"
                response = self.http.get(url, timeout=2, allow_redirects=False)
                healthy = response.status_code in (200, 401)
            except requests.RequestException:
                healthy = False
            self.health[provider.name] = {"ok": healthy, "last_try": time.time()}
            if healthy:
                found.append(provider.name)
        return found

    def _available(self, chat_id: int | None = None) -> list[Provider]:
        if chat_id and self.overrides.get(chat_id):
            preferred = self.get(self.overrides[chat_id])
            if preferred and preferred.enabled:
                return [preferred]
        now = time.time()
        return sorted(
            [
                provider for provider in self.providers
                if provider.enabled
                and not (
                    self.health.get(provider.name, {}).get("ok") is False
                    and now - self.health[provider.name].get("last_try", 0) < 60
                )
            ],
            key=lambda provider: provider.priority,
        )

    @staticmethod
    def _generation_settings(provider: Provider, max_tokens: int | None, temperature: float | None) -> tuple[int, float]:
        tokens = provider.max_tokens if max_tokens is None else max_tokens
        temp = provider.temperature if temperature is None else temperature
        if isinstance(tokens, bool) or not isinstance(tokens, int) or not 1 <= tokens <= 32768:
            raise ValueError("max_tokens must be between 1 and 32768")
        if isinstance(temp, bool) or not isinstance(temp, (int, float)) or not math.isfinite(float(temp)) or not 0 <= temp <= 2:
            raise ValueError("temperature must be between 0 and 2")
        return tokens, float(temp)

    def _call_openai(self, provider: Provider, prompt: str, system: str | None,
                     max_tokens: int | None = None, temperature: float | None = None) -> str:
        tokens, temp = self._generation_settings(provider, max_tokens, temperature)
        headers = {"Content-Type": "application/json"}
        if provider.api_key:
            headers["Authorization"] = f"Bearer {provider.api_key}"
        headers.update(provider.extra_headers)
        messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
        body = {"model": provider.model, "messages": messages, "temperature": temp, "max_tokens": tokens, "stream": False}
        body.update(provider.extra_body)
        response = self.http.post(
            f"{provider.base_url.rstrip('/')}/chat/completions",
            json=body, headers=headers, timeout=provider.timeout, allow_redirects=False,
        )
        response.raise_for_status()
        return response.json()["choices"][0]["message"]["content"]

    def _call_ollama(self, provider: Provider, prompt: str, system: str | None,
                     max_tokens: int | None = None, temperature: float | None = None) -> str:
        tokens, temp = self._generation_settings(provider, max_tokens, temperature)
        messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
        body = {"model": provider.model, "messages": messages, "stream": False,
                "options": {"temperature": temp, "num_predict": tokens}}
        response = self.http.post(
            f"{provider.base_url.rstrip('/')}/api/chat",
            json=body, timeout=provider.timeout, allow_redirects=False,
        )
        response.raise_for_status()
        return response.json()["message"]["content"]

    def _call_pollinations(self, provider: Provider, prompt: str, system: str | None,
                           max_tokens: int | None = None, temperature: float | None = None) -> str:
        import urllib.parse
        tokens, temp = self._generation_settings(provider, max_tokens, temperature)
        full = f"{system}\n\n{prompt}" if system else prompt
        response = self.http.get(
            f"{provider.base_url.rstrip('/')}/{urllib.parse.quote(full)}",
            params={"model": provider.model or "openai", "max_tokens": tokens, "temperature": temp},
            timeout=provider.timeout, allow_redirects=False,
        )
        response.raise_for_status()
        return response.text

    def _call_huggingface(self, provider: Provider, prompt: str, system: str | None,
                          max_tokens: int | None = None, temperature: float | None = None) -> str:
        tokens, temp = self._generation_settings(provider, max_tokens, temperature)
        headers = {"Content-Type": "application/json"}
        if provider.api_key:
            headers["Authorization"] = f"Bearer {provider.api_key}"
        full = f"{system}\n\n{prompt}" if system else prompt
        body = {"inputs": full, "parameters": {
            "max_new_tokens": tokens, "temperature": temp, "return_full_text": False,
        }}
        response = self.http.post(
            f"{provider.base_url.rstrip('/')}/models/{provider.model}",
            json=body, headers=headers, timeout=provider.timeout, allow_redirects=False,
        )
        response.raise_for_status()
        data = response.json()
        if isinstance(data, list) and data:
            return data[0].get("generated_text", "")
        return str(data)

    def _call(self, provider: Provider, prompt: str, system: str | None,
              max_tokens: int | None = None, temperature: float | None = None) -> str:
        handlers = {
            "openai": self._call_openai, "ollama": self._call_ollama,
            "pollinations": self._call_pollinations, "huggingface": self._call_huggingface,
        }
        try:
            handler = handlers[provider.kind]
        except KeyError:
            raise ValueError("unsupported provider kind") from None
        return handler(provider, prompt, system, max_tokens, temperature)

    def ask(
        self, prompt: str, system: str | None = None, chat_id: int | None = None,
        max_tokens: int | None = None, temperature: float | None = None,
    ) -> tuple[str | None, str | None]:
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 100_000:
            raise ValueError("prompt must contain 1-100000 characters")
        if system is not None and (not isinstance(system, str) or len(system) > 20_000):
            raise ValueError("system prompt must contain at most 20000 characters")
        if max_tokens is not None and (
            isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or not 1 <= max_tokens <= 32768
        ):
            raise ValueError("max_tokens must be between 1 and 32768")
        if temperature is not None and (
            isinstance(temperature, bool) or not isinstance(temperature, (int, float))
            or not math.isfinite(float(temperature)) or not 0 <= temperature <= 2
        ):
            raise ValueError("temperature must be between 0 and 2")
        chain = self._available(chat_id)
        last_fail = None
        for provider in chain:
            started = time.time()
            try:
                output = self._call(provider, prompt, system, max_tokens, temperature)
                elapsed = int((time.time() - started) * 1000)
                if isinstance(output, str) and output.strip():
                    stats = self.stats[provider.name]
                    stats["calls"] += 1
                    stats["success"] += 1
                    stats["total_ms"] += elapsed
                    self.health[provider.name] = {"ok": True, "last_try": time.time()}
                    if last_fail:
                        self.history.append({"from": last_fail, "to": provider.name, "reason": "fallback", "ts": time.time()})
                    return output.strip(), provider.name
                raise ValueError("provider returned an empty response")
            except Exception as error:  # noqa: BLE001 - adapters wrap provider-specific request failures
                elapsed = int((time.time() - started) * 1000)
                stats = self.stats[provider.name]
                stats["calls"] += 1
                stats["fail"] += 1
                stats["total_ms"] += elapsed
                stats["last_error"] = type(error).__name__
                self.health[provider.name] = {"ok": False, "last_try": time.time(), "error": type(error).__name__}
                self.history.append({"from": provider.name, "to": None, "reason": type(error).__name__, "ts": time.time()})
                last_fail = provider.name
                logger.info("Provider %s failed (%s)", provider.name, type(error).__name__)
        return None, None

    def test(self, name: str) -> tuple[bool, str]:
        provider = self.get(name)
        if not provider:
            return False, "پیدا نشد"
        started = time.time()
        try:
            output = self._call(provider, "Say OK.", None)
            elapsed = int((time.time() - started) * 1000)
            self.health[provider.name] = {"ok": True, "last_try": time.time()}
            return True, f"{elapsed}ms | {(output or '')[:60]}"
        except Exception as error:  # noqa: BLE001 - provider SDK exceptions vary by client
            self.health[provider.name] = {"ok": False, "last_try": time.time(), "error": type(error).__name__}
            return False, type(error).__name__

    def status_all(self) -> list[dict[str, Any]]:
        output = []
        for provider in self.all_sorted():
            health = self.health.get(provider.name, {})
            ok = health.get("ok")
            icon = "🟢" if ok else ("🔴" if ok is False else "⚪")
            local = urlsplit(provider.base_url).hostname in {"localhost", "127.0.0.1", "::1"}
            key_icon = "🔑" if provider.api_key else ("🆓" if provider.kind == "pollinations" else ("🏠" if local else "🔓"))
            output.append({
                "name": provider.name, "kind": provider.kind, "model": provider.model,
                "priority": provider.priority, "enabled": provider.enabled,
                "icon": icon, "key": key_icon, "health": {"ok": ok, "last_try": health.get("last_try")},
            })
        return output

    def stats_summary(self) -> dict[str, Any]:
        total_calls = sum(item["calls"] for item in self.stats.values())
        total_ok = sum(item["success"] for item in self.stats.values())
        total_ms = sum(item["total_ms"] for item in self.stats.values())
        average = total_ms / total_ok / 1000 if total_ok else 0
        return {
            "calls": total_calls, "success": total_ok, "avg_sec": round(average, 2),
            "per_provider": {name: dict(value) for name, value in self.stats.items()},
            "history": list(self.history)[-10:],
        }

    def reset_stats(self) -> None:
        self.stats.clear()
        self.history.clear()

    def export_config(self) -> dict[str, Any]:
        """Export settings without exposing API keys or provider error contents."""
        with self.lock:
            providers = []
            for provider in self.providers:
                item = asdict(provider)
                item.pop("api_key", None)
                item["api_key_configured"] = bool(provider.api_key)
                providers.append(item)
            return {"providers": providers, "overrides": {str(key): value for key, value in self.overrides.items()}}

    def import_config(self, data: dict[str, Any]) -> bool:
        """Import non-secret settings; preserve local keys for matching provider names."""
        if not isinstance(data, dict) or not isinstance(data.get("providers"), list):
            return False
        existing_keys = {provider.name: provider.api_key for provider in self.providers}
        imported: list[Provider] = []
        names: set[str] = set()
        try:
            for raw in data["providers"]:
                if not isinstance(raw, dict):
                    return False
                item = dict(raw)
                item.pop("api_key", None)
                item.pop("api_key_configured", None)
                provider = validate_provider(Provider(**item, api_key=existing_keys.get(item.get("name"), "")))
                if provider.name in names:
                    return False
                names.add(provider.name)
                imported.append(provider)
            raw_overrides = data.get("overrides", {})
            if not isinstance(raw_overrides, dict):
                return False
            overrides = {}
            for key, value in raw_overrides.items():
                chat_id = int(key)
                if chat_id <= 0 or value not in names:
                    return False
                overrides[chat_id] = value
        except (TypeError, ValueError):
            return False
        with self.lock:
            self.providers = imported
            self.overrides = overrides
            self._save()
            self._save_overrides()
        return True
