"""OS-backed provider credential storage; plaintext fallbacks are prohibited."""

from __future__ import annotations

import re
from typing import Any

_PROVIDER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_TRUSTED_BACKEND_PREFIXES = (
    "keyring.backends.Windows",
    "keyring.backends.macOS",
    "keyring.backends.SecretService",
    "keyring.backends.kwallet",
)


class ProviderCredentialStore:
    """Store API keys only in an explicitly trusted system credential backend."""

    SERVICE = "MR_SIAVASH_AI_ROUTER"

    def __init__(self, keyring_api: Any = None) -> None:
        if keyring_api is None:
            try:
                import keyring
            except ImportError:
                keyring = None
            self._keyring = keyring
        else:
            self._keyring = keyring_api

    def _trusted(self) -> bool:
        if self._keyring is None:
            return False
        try:
            backend = self._keyring.get_keyring()
            module = type(backend).__module__
            priority = float(getattr(backend, "priority", 0))
            return priority > 0 and module.startswith(_TRUSTED_BACKEND_PREFIXES)
        except Exception:  # noqa: BLE001 - platform keyring backends expose different exceptions
            return False

    @staticmethod
    def _account(provider_name: str) -> str:
        if not isinstance(provider_name, str) or not _PROVIDER_RE.fullmatch(provider_name):
            raise ValueError("provider name is invalid")
        return f"provider:{provider_name}"

    def get(self, provider_name: str) -> str | None:
        account = self._account(provider_name)
        if not self._trusted():
            return None
        try:
            value = self._keyring.get_password(self.SERVICE, account)
        except Exception:  # noqa: BLE001 - keyring backend errors vary by platform
            return None
        return value if isinstance(value, str) and value else None

    def set(self, provider_name: str, secret: str) -> None:
        account = self._account(provider_name)
        if not isinstance(secret, str) or not secret or len(secret) > 4096:
            raise ValueError("provider API key must contain 1-4096 characters")
        if not self._trusted():
            raise RuntimeError("No trusted OS credential store is available; refusing plaintext fallback")
        try:
            self._keyring.set_password(self.SERVICE, account, secret)
            if self._keyring.get_password(self.SERVICE, account) != secret:
                raise RuntimeError("OS credential store did not confirm the stored value")
        except Exception:  # noqa: BLE001 - do not leak credential-store exception details
            raise RuntimeError("Could not save provider credential in the OS credential store") from None

    def delete(self, provider_name: str) -> None:
        account = self._account(provider_name)
        if not self._trusted():
            return
        try:
            self._keyring.delete_password(self.SERVICE, account)
        except Exception:  # noqa: BLE001 - backend-specific missing-secret errors
            # Missing credentials are equivalent to an already-cleared state.
            return
