"""Outbound-only bridge between Cloudflare Worker and the loopback-only Hub."""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sys
import time
from dataclasses import dataclass
from getpass import getpass
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import RFC_4122, UUID, uuid4

LOGGER = logging.getLogger("mr_siavash_bridge")
SERVICE_NAME = "MR_SIAVASH_EL_IR_BOT"
BRIDGE_SECRET_ACCOUNT = "bridge-shared-secret"
HUB_CLIENT_ID_DEFAULT = "3a1c9d72-6f84-4b35-9e21-7d0c8a6f4b52"
DEFAULT_WORKER_URL = "https://mr-siavash-el-ir-bot.mrsiavashirbot.workers.dev"
EXPECTED_WORKER_HOST = "mr-siavash-el-ir-bot.mrsiavashirbot.workers.dev"
MAX_RESPONSE_BYTES = 64 * 1024
MAX_BRIDGE_REPLY_UTF16_UNITS = 3900


def canonical_bridge_correlation_id(value: object) -> str | None:
    """Accept only canonical RFC 4122 UUIDs for diagnostic cross-service tracing."""
    if not isinstance(value, str) or len(value) != 36:
        return None
    try:
        parsed = UUID(value)
    except (ValueError, TypeError, AttributeError):
        return None
    if parsed.variant != RFC_4122 or parsed.version not in {1, 2, 3, 4, 5, 6, 7, 8}:
        return None
    if str(parsed) != value:
        return None
    return value


class BridgeError(RuntimeError):
    """A safe, user-displayable bridge failure."""


def _truncate_bridge_reply(value: str) -> str:
    """Fit a reply to the Worker contract in UTF-16 units without splitting Unicode."""
    if not isinstance(value, str):
        raise BridgeError("Bridge reply must be text.")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise BridgeError("Bridge reply contains invalid Unicode text.") from None
    if not value.strip():
        raise BridgeError("Bridge reply must not be empty.")

    parts: list[str] = []
    used_units = 0
    for character in value:
        units = 2 if ord(character) > 0xFFFF else 1
        if used_units + units > MAX_BRIDGE_REPLY_UTF16_UNITS:
            break
        parts.append(character)
        used_units += units

    result = "".join(parts)
    if not result.strip():
        raise BridgeError("Bridge reply is empty after applying the size limit.")
    return result


class HubHTTPError(BridgeError):
    """A Hub HTTP failure with a machine-readable status code."""

    def __init__(self, status_code: int) -> None:
        self.status_code = status_code
        super().__init__(f"Service request failed with HTTP {status_code}.")


class NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        return None


def load_local_env(path: str = ".env") -> None:
    env_file = Path(path)
    if not env_file.is_file():
        return
    for raw_line in env_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key.replace("_", "").isalnum():
            os.environ.setdefault(key, value)


def validate_worker_url(value: str) -> str:
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or parsed.hostname != EXPECTED_WORKER_HOST
        or parsed.port not in (None, 443)
        or parsed.username
        or parsed.password
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        raise BridgeError("BRIDGE_BASE_URL must be the approved Cloudflare Worker HTTPS origin.")
    return f"https://{EXPECTED_WORKER_HOST}"


def validate_hub_url(value: str) -> str:
    parsed = urlsplit(value)
    if (
        parsed.scheme != "http"
        or parsed.hostname != "127.0.0.1"
        or parsed.port != 8000
        or parsed.username
        or parsed.password
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        raise BridgeError("HUB_API_BASE_URL must be exactly http://127.0.0.1:8000.")
    return "http://127.0.0.1:8000"


def signing_message(timestamp: str, nonce: str, method: str, path: str, body: bytes) -> bytes:
    digest = hashlib.sha256(body).hexdigest()
    return f"{timestamp}\n{nonce}\n{method.upper()}\n{path}\n{digest}".encode()


def sign_request(secret: str, timestamp: str, nonce: str, method: str, path: str, body: bytes) -> str:
    return hmac.new(
        secret.encode("utf-8"),
        signing_message(timestamp, nonce, method, path, body),
        hashlib.sha256,
    ).hexdigest()


def _keyring_module():
    try:
        import keyring
    except ImportError as exc:
        raise BridgeError("The keyring package is missing. Install requirements.txt first.") from exc
    try:
        backend = keyring.get_keyring()
        if float(getattr(backend, "priority", 0)) <= 0:
            raise BridgeError("No trusted operating-system credential store is available; refusing plaintext fallback.")
    except BridgeError:
        raise
    except Exception as exc:
        raise BridgeError("The operating-system credential store is unavailable.") from exc
    return keyring


def store_bridge_secret(secret: str) -> None:
    if len(secret) < 32:
        raise BridgeError("The bridge shared secret must contain at least 32 characters.")
    keyring = _keyring_module()
    try:
        keyring.set_password(SERVICE_NAME, BRIDGE_SECRET_ACCOUNT, secret)
    except Exception as exc:
        raise BridgeError("Could not store the bridge secret in the operating-system credential store.") from exc


def load_bridge_secret() -> str:
    keyring = _keyring_module()
    try:
        secret = keyring.get_password(SERVICE_NAME, BRIDGE_SECRET_ACCOUNT)
        if not secret:
            supplied = os.getenv("BRIDGE_SHARED_SECRET", "").strip()
            if supplied:
                keyring.set_password(SERVICE_NAME, BRIDGE_SECRET_ACCOUNT, supplied)
                secret = supplied
    except Exception as exc:
        raise BridgeError("Could not read the bridge secret from the operating-system credential store.") from exc
    if not secret or len(secret) < 32:
        raise BridgeError("Bridge secret is not configured. Run: python bridge.py --init-secret")
    return secret


@dataclass(frozen=True)
class BridgeConfig:
    worker_base_url: str
    hub_base_url: str
    client_id: str
    telegram_owner_id: int
    shared_secret: str

    @classmethod
    def from_env(cls) -> BridgeConfig:
        worker = validate_worker_url(os.getenv("BRIDGE_BASE_URL", DEFAULT_WORKER_URL).strip())
        hub = validate_hub_url(os.getenv("HUB_API_BASE_URL", "http://127.0.0.1:8000").strip())
        client_id = os.getenv("HUB_CLIENT_ID", HUB_CLIENT_ID_DEFAULT).strip()
        if len(client_id) != 36 or client_id.count("-") != 4:
            raise BridgeError("HUB_CLIENT_ID is invalid.")
        raw_owner = os.getenv("TELEGRAM_OWNER_ID", "").strip()
        if not raw_owner.isdigit() or int(raw_owner) <= 0:
            raise BridgeError("TELEGRAM_OWNER_ID must be the owner's positive numeric Telegram ID.")
        return cls(
            worker_base_url=worker,
            hub_base_url=hub,
            client_id=client_id,
            telegram_owner_id=int(raw_owner),
            shared_secret=load_bridge_secret(),
        )


@dataclass
class BridgeMetrics:
    """Process-local aggregate counters; never stores job or owner identifiers."""

    poll_attempts: int = 0
    idle_polls: int = 0
    jobs_completed: int = 0
    handler_failures: int = 0
    transport_failures: int = 0
    shutdowns: int = 0

    def snapshot(self) -> dict[str, int]:
        return {
            "poll_attempts": self.poll_attempts,
            "idle_polls": self.idle_polls,
            "jobs_completed": self.jobs_completed,
            "handler_failures": self.handler_failures,
            "transport_failures": self.transport_failures,
            "shutdowns": self.shutdowns,
        }


def _log_hub_request(request_id: str | None, method: str, route_template: str | None,
                     status_code: int | None, outcome: str) -> None:
    if request_id is not None and route_template is not None:
        LOGGER.info(
            "hub_request_completed request_id=%s method=%s route_template=%s status_code=%s outcome=%s",
            request_id,
            method.upper(),
            route_template,
            status_code,
            outcome,
            extra={
                "request_id": request_id,
                "method": method.upper(),
                "route_template": route_template,
                "status_code": status_code,
                "outcome": outcome,
            },
        )


def request_json(
    url: str,
    method: str,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    *,
    request_id: str | None = None,
    route_template: str | None = None,
) -> dict[str, Any]:
    request = Request(
        url,
        data=body,
        headers={"Accept": "application/json", **(headers or {})},
        method=method,
    )
    opener = build_opener(NoRedirectHandler())
    try:
        with opener.open(request, timeout=10) as response:
            status_code = response.status
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                _log_hub_request(request_id, method, route_template, status_code, "invalid_response")
                raise BridgeError("A remote response exceeded the configured size limit.")
            result = json.loads(raw.decode("utf-8"))
    except HTTPError as exc:
        _log_hub_request(request_id, method, route_template, exc.code, "http_error")
        raise HubHTTPError(exc.code) from None
    except (URLError, TimeoutError, OSError):
        _log_hub_request(request_id, method, route_template, None, "transport_error")
        raise BridgeError("A required service is unavailable or unreachable.") from None
    except (UnicodeDecodeError, json.JSONDecodeError):
        _log_hub_request(request_id, method, route_template, locals().get("status_code"), "invalid_response")
        raise BridgeError("A service returned an invalid response.") from None
    if not isinstance(result, dict):
        _log_hub_request(request_id, method, route_template, status_code, "invalid_response")
        raise BridgeError("A service returned an unexpected response.")
    _log_hub_request(request_id, method, route_template, status_code, "success")
    return result


class LocalBridge:
    def __init__(self, config: BridgeConfig, keyring_module=None) -> None:
        self.config = config
        self.keyring = keyring_module or _keyring_module()
        self.metrics = BridgeMetrics()
        self._metrics_last_log = time.monotonic()

    def _metric_counters(self) -> BridgeMetrics:
        metrics = getattr(self, "metrics", None)
        if not isinstance(metrics, BridgeMetrics):
            metrics = BridgeMetrics()
            self.metrics = metrics
        return metrics

    def metrics_snapshot(self) -> dict[str, int]:
        """Return aggregate counters only; no owner, chat, job, payload or credential data."""
        return self._metric_counters().snapshot()

    def _log_metrics(self, *, force: bool = False) -> None:
        now = time.monotonic()
        last = getattr(self, "_metrics_last_log", now)
        if not force and now - last < 60:
            return
        snapshot = self.metrics_snapshot()
        LOGGER.info(
            "bridge_metrics poll_attempts=%d idle_polls=%d jobs_completed=%d "
            "handler_failures=%d transport_failures=%d shutdowns=%d",
            snapshot["poll_attempts"],
            snapshot["idle_polls"],
            snapshot["jobs_completed"],
            snapshot["handler_failures"],
            snapshot["transport_failures"],
            snapshot["shutdowns"],
            extra={"event": "bridge_metrics", **snapshot},
        )
        self._metrics_last_log = now

    def _credential_account(self) -> str:
        return f"hub-client:{self.config.client_id}:{self.config.telegram_owner_id}"

    def _load_hub_session(self) -> dict[str, Any] | None:
        try:
            raw = self.keyring.get_password(SERVICE_NAME, self._credential_account())
            if not raw:
                return None
            session = json.loads(raw)
        except Exception as exc:
            raise BridgeError("Could not read the paired Hub credentials from the OS credential store.") from exc
        if not isinstance(session, dict) or not session.get("refresh_token"):
            raise BridgeError("Stored Hub credentials are invalid; revoke and pair the client again.")
        return session

    def _save_hub_session(self, session: dict[str, Any]) -> None:
        safe = {
            "access_token": session["access_token"],
            "refresh_token": session["refresh_token"],
            "access_expires_at": int(session["access_expires_at"]),
            "scopes": list(session.get("scopes", [])),
        }
        try:
            self.keyring.set_password(
                SERVICE_NAME,
                self._credential_account(),
                json.dumps(safe, separators=(",", ":")),
            )
        except Exception as exc:
            raise BridgeError("Could not securely store Hub credentials in the OS credential store.") from exc

    def _hub_request(
        self,
        path: str,
        method: str = "GET",
        payload: dict[str, Any] | None = None,
        access_token: str | None = None,
        extra_headers: dict[str, str] | None = None,
        request_id: str | None = None,
        correlation_id: str | None = None,
    ) -> dict[str, Any]:
        request_id = request_id or str(uuid4())
        if canonical_bridge_correlation_id(request_id) is None:
            raise BridgeError("Hub request ID is invalid.")
        if correlation_id is not None and canonical_bridge_correlation_id(correlation_id) is None:
            raise BridgeError("Bridge correlation ID is invalid.")
        headers = {"Content-Type": "application/json"}
        reserved_headers = {
            "authorization",
            "content-type",
            "x-telegram-user-id",
            "x-request-id",
            "x-correlation-id",
        }
        if access_token:
            headers["Authorization"] = f"Bearer {access_token}"
            headers["X-Telegram-User-Id"] = str(self.config.telegram_owner_id)
        if extra_headers:
            for name, value in extra_headers.items():
                if not isinstance(name, str) or name.lower() in reserved_headers:
                    continue
                headers[name] = value
        headers["X-Request-ID"] = request_id
        if correlation_id is not None:
            headers["X-Correlation-ID"] = correlation_id
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8") if payload is not None else None
        route_path = urlsplit(path).path
        route_templates = {
            "/integrations/telegram/exchange": "/integrations/telegram/exchange",
            "/integrations/telegram/refresh": "/integrations/telegram/refresh",
            "/integrations/telegram/status": "/integrations/telegram/status",
            "/integrations/telegram/tasks": "/integrations/telegram/tasks",
        }
        route_template = route_templates.get(route_path, "unmatched")
        if route_path.startswith("/integrations/telegram/tasks/") and route_path.endswith("/result"):
            route_template = "/integrations/telegram/tasks/{task_id}/result"
        return request_json(
            self.config.hub_base_url + path,
            method,
            body,
            headers,
            request_id=request_id,
            route_template=route_template,
        )

    def _pair(self, pairing_code: str, correlation_id: str | None = None) -> str:
        if self._load_hub_session():
            return "این کلاینت قبلاً جفت‌سازی شده است. برای بررسی اتصال /status را بفرست."
        result = self._hub_request(
            "/integrations/telegram/exchange",
            "POST",
            {
                "pairing_code": pairing_code,
                "telegram_user_id": self.config.telegram_owner_id,
                "client_id": self.config.client_id,
            },
            correlation_id=correlation_id,
        )
        if not result.get("access_token") or not result.get("refresh_token"):
            raise BridgeError("پاسخ جفت‌سازی HUB کامل نیست.")
        self._save_hub_session({
            "access_token": result["access_token"],
            "refresh_token": result["refresh_token"],
            "access_expires_at": int(time.time()) + int(result.get("expires_in", 900)),
            "scopes": result.get("scopes", ["status:read"]),
        })
        return "اتصال امن به HUB محلی برقرار شد. اعتبارنامه‌ها فقط در OS Keyring ذخیره شدند. ✨"

    def _refresh_session(
        self, session: dict[str, Any], correlation_id: str | None = None
    ) -> None:
        refreshed = self._hub_request(
            "/integrations/telegram/refresh",
            "POST",
            {
                "refresh_token": session["refresh_token"],
                "telegram_user_id": self.config.telegram_owner_id,
            },
            correlation_id=correlation_id,
        )
        if not refreshed.get("access_token"):
            raise BridgeError("HUB نتوانست نشست کلاینت را تمدید کند؛ اتصال را بررسی یا دوباره جفت‌سازی کن.")
        session["access_token"] = refreshed["access_token"]
        session["access_expires_at"] = int(time.time()) + int(refreshed.get("expires_in", 900))
        session["scopes"] = refreshed.get("scopes", session.get("scopes", []))
        self._save_hub_session(session)

    def _session(self, correlation_id: str | None = None) -> dict[str, Any] | None:
        session = self._load_hub_session()
        if not session:
            return None
        if int(session.get("access_expires_at", 0)) <= int(time.time()) + 30:
            self._refresh_session(session, correlation_id=correlation_id)
        return session

    def _hub_authenticated_request(
        self,
        path: str,
        session: dict[str, Any],
        method: str = "GET",
        payload: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
        correlation_id: str | None = None,
    ) -> dict[str, Any]:
        request_id = str(uuid4())
        try:
            return self._hub_request(
                path,
                method,
                payload,
                access_token=session["access_token"],
                extra_headers=extra_headers,
                request_id=request_id,
                correlation_id=correlation_id,
            )
        except HubHTTPError as exc:
            if exc.status_code != 401:
                raise
        self._refresh_session(session, correlation_id=correlation_id)
        return self._hub_request(
            path,
            method,
            payload,
            access_token=session["access_token"],
            extra_headers=extra_headers,
            request_id=request_id,
            correlation_id=correlation_id,
        )

    def _signed_worker_post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        timestamp = str(int(time.time()))
        nonce = secrets.token_urlsafe(24)
        signature = sign_request(self.config.shared_secret, timestamp, nonce, "POST", path, body)
        return request_json(
            self.config.worker_base_url + path,
            "POST",
            body,
            {
                "Content-Type": "application/json",
                "X-Bridge-Timestamp": timestamp,
                "X-Bridge-Nonce": nonce,
                "X-Bridge-Signature": signature,
            },
        )

    def pull_one(self) -> dict[str, Any] | None:
        result = self._signed_worker_post("/bridge/pull", {})
        job = result.get("job")
        return job if isinstance(job, dict) else None

    def process_job(self, job: dict[str, Any]) -> str:
        try:
            job_user_id = int(job.get("telegram_user_id", 0))
            job_chat_id = int(job.get("chat_id", 0))
        except (TypeError, ValueError):
            return "درخواست به دلیل شناسه نامعتبر رد شد."
        if job_user_id != self.config.telegram_owner_id or job_chat_id != self.config.telegram_owner_id:
            return "درخواست به دلیل عدم تطابق شناسه مالک رد شد."
        correlation_id = canonical_bridge_correlation_id(job.get("job_id"))
        if correlation_id is None:
            return "درخواست به دلیل شناسه هم‌بستگی نامعتبر رد شد."
        payload = job.get("payload")
        if not isinstance(payload, dict):
            return "درخواست دریافتی معتبر نبود."
        command = payload.get("command")
        try:
            if command == "pair":
                code = payload.get("pairing_code")
                if not isinstance(code, str) or not 32 <= len(code) <= 128:
                    return "کد جفت‌سازی معتبر نیست."
                return self._pair(code, correlation_id=correlation_id)
            session = self._session(correlation_id=correlation_id)
            if not session:
                return "هنوز به HUB متصل نشده‌ای. ابتدا از پنل محلی HUB کد یک‌بارمصرف بساز و سپس /pair CODE را ارسال کن."
            if command == "status":
                status = self._hub_authenticated_request(
                    "/integrations/telegram/status",
                    session=session,
                    correlation_id=correlation_id,
                )
                scopes = status.get("scopes", [])
                return (
                    "وضعیت HUB: متصل و احراز هویت‌شده ✨\n"
                    f"شناسه کلاینت: {status.get('client_id', self.config.client_id)}\n"
                    f"مجوزها: {', '.join(scopes) if scopes else 'بدون مجوز'}"
                )
            if command == "tasks":
                if "tasks:read" not in session.get("scopes", []):
                    return "مجوز tasks:read برای این ربات صادر نشده است. سطح دسترسی را از پنل HUB مدیریت کن."
                result = self._hub_authenticated_request(
                    "/integrations/telegram/tasks?limit=10",
                    session=session,
                    correlation_id=correlation_id,
                )
                tasks = result.get("tasks", [])
                if not tasks:
                    return "در حال حاضر کاری برای نمایش وجود ندارد."
                lines = []
                for index, task in enumerate(tasks[:10], 1):
                    description = str(task.get("description") or task.get("task_type") or "کار")[:120]
                    task_id = str(task.get("task_id") or "شناسه ناموجود")[:36]
                    lines.append(f"{index}. [{task_id}] {description} — {task.get('status', 'نامشخص')}")
                return "\n".join(lines)
            if command == "task":
                if "tasks:create" not in session.get("scopes", []):
                    return "مجوز tasks:create برای این ربات صادر نشده است. سطح دسترسی را از پنل HUB مدیریت کن."
                task_type = payload.get("task_type")
                description = payload.get("description")
                idempotency_key = payload.get("idempotency_key")
                if not isinstance(task_type, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", task_type):
                    return "نوع کار معتبر نیست."
                if not isinstance(description, str) or not description.strip() or len(description) > 500:
                    return "شرح کار باید بین ۱ تا ۵۰۰ نویسه باشد."
                if not isinstance(idempotency_key, str) or not re.fullmatch(r"[!-~]{8,255}", idempotency_key):
                    return "شناسه یکتای درخواست معتبر نیست؛ دوباره فرمان را ارسال کن."
                created = self._hub_authenticated_request(
                    "/integrations/telegram/tasks",
                    session,
                    "POST",
                    {"task_type": task_type, "description": description.strip()},
                    extra_headers={"Idempotency-Key": idempotency_key},
                    correlation_id=correlation_id,
                )
                task_id = created.get("task_id", "نامشخص")
                status = created.get("status", "نامشخص")
                risk = created.get("risk_class", "نامشخص")
                if status == "waiting_approval":
                    state_text = "برای بررسی و تأیید مالک در HUB ثبت شد؛ از طریق ربات تأیید نمی‌شود."
                elif status == "queued":
                    state_text = "پس از ارزیابی سیاست HUB در صف قرار گرفت."
                else:
                    state_text = f"وضعیت فعلی: {status}"
                return f"کار در HUB ثبت شد.\nشناسه: {task_id}\nنوع: {task_type}\nریسک: {risk}\n{state_text}"
            if command == "task_result":
                if "tasks:result" not in session.get("scopes", []):
                    return "مجوز tasks:result برای این ربات صادر نشده است. سطح دسترسی را از پنل HUB مدیریت کن."
                task_id = payload.get("task_id")
                if not isinstance(task_id, str) or not re.fullmatch(
                    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
                    task_id,
                ):
                    return "شناسه کار معتبر نیست."
                result = self._hub_authenticated_request(
                    f"/integrations/telegram/tasks/{task_id}/result",
                    session=session,
                    correlation_id=correlation_id,
                )
                rendered = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
                if len(rendered) > 3500:
                    rendered = rendered[:3500] + "… [ادامه نتیجه محدود شد]"
                return f"نتیجه کار {task_id}:\n{rendered}"
            return "این فرمان در Bridge تعریف نشده است."
        except BridgeError as exc:
            self._metric_counters().handler_failures += 1
            return str(exc)

    def complete(self, job: dict[str, Any], reply: str) -> None:
        safe_reply = _truncate_bridge_reply(reply)
        self._signed_worker_post(
            "/bridge/complete",
            {
                "job_id": job.get("job_id"),
                "lease_token": job.get("lease_token"),
                "reply": safe_reply,
            },
        )

    def run_once(self) -> bool:
        metrics = self._metric_counters()
        metrics.poll_attempts += 1
        try:
            job = self.pull_one()
        except Exception:
            metrics.transport_failures += 1
            self._log_metrics()
            raise
        if not job:
            metrics.idle_polls += 1
            self._log_metrics()
            return False
        try:
            reply = self.process_job(job)
        except Exception:
            metrics.handler_failures += 1
            self._log_metrics()
            raise
        try:
            self.complete(job, reply)
        except Exception:
            metrics.transport_failures += 1
            self._log_metrics()
            raise
        metrics.jobs_completed += 1
        self._log_metrics()
        return True

    def run(self) -> None:
        LOGGER.info("Local Bridge started. Hub access is restricted to loopback.")
        backoff = 2
        while True:
            try:
                processed = self.run_once()
                backoff = 2
                if not processed:
                    time.sleep(2)
            except KeyboardInterrupt:
                self._metric_counters().shutdowns += 1
                self._log_metrics(force=True)
                LOGGER.info("Shutdown requested.")
                return
            except BridgeError as exc:
                LOGGER.warning("Bridge cycle unavailable: %s", exc)
                self._log_metrics()
                time.sleep(backoff)
                backoff = min(backoff * 2, 30)
            except Exception:
                LOGGER.exception("Unexpected bridge failure; retrying safely.")
                self._log_metrics()
                time.sleep(backoff)
                backoff = min(backoff * 2, 30)


def main() -> int:
    parser = argparse.ArgumentParser(description="Outbound-only Telegram to local Hub bridge")
    parser.add_argument("--init-secret", action="store_true", help="Store the Cloudflare bridge secret in the OS credential store")
    args = parser.parse_args()
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO").upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    load_local_env()
    try:
        if args.init_secret:
            secret = getpass("Paste the Cloudflare BRIDGE_SHARED_SECRET (input hidden): ").strip()
            store_bridge_secret(secret)
            LOGGER.info("Bridge secret stored in the operating-system credential store.")
            return 0
        config = BridgeConfig.from_env()
        LocalBridge(config).run()
    except BridgeError as exc:
        LOGGER.error("%s", exc)
        return 2
    except KeyboardInterrupt:
        LOGGER.info("Shutdown requested.")
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
