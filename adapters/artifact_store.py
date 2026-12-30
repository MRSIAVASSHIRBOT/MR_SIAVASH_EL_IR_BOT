"""Encrypted, owner/chat-scoped local artifact storage for isolated development."""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .media import validate_attachment_ref
from .toolkit import MAX_FILE_BYTES, AdapterError

MAX_ARTIFACT_BYTES = 20 * 1024 * 1024
ARTIFACT_REF_PATTERN = re.compile(r"^[A-Za-z0-9_-]{16,128}$")


def _positive_id(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise AdapterError(f"{label} must be a positive integer")
    return value


def _validate_signature(content_type: str, data: bytes) -> None:
    signatures = {
        "image/jpeg": lambda value: value.startswith(b"\xff\xd8\xff"),
        "image/png": lambda value: value.startswith(b"\x89PNG\r\n\x1a\n"),
        "image/webp": lambda value: len(value) >= 12 and value.startswith(b"RIFF") and value[8:12] == b"WEBP",
        "application/pdf": lambda value: value.startswith(b"%PDF-"),
        "application/zip": lambda value: value.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")),
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document": lambda value: value.startswith(b"PK\x03\x04"),
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": lambda value: value.startswith(b"PK\x03\x04"),
        "audio/ogg": lambda value: value.startswith(b"OggS"),
        "audio/opus": lambda value: value.startswith(b"OggS"),
        "audio/wav": lambda value: len(value) >= 12 and value.startswith(b"RIFF") and value[8:12] == b"WAVE",
        "audio/flac": lambda value: value.startswith(b"fLaC"),
        "audio/mpeg": lambda value: value.startswith(b"ID3") or (len(value) >= 2 and value[0] == 0xFF and (value[1] & 0xE0) == 0xE0),
        "video/mp4": lambda value: len(value) >= 12 and value[4:8] == b"ftyp",
        "audio/mp4": lambda value: len(value) >= 12 and value[4:8] == b"ftyp",
        "video/webm": lambda value: value.startswith(b"\x1a\x45\xdf\xa3"),
        "audio/webm": lambda value: value.startswith(b"\x1a\x45\xdf\xa3"),
        "image/gif": lambda value: value.startswith((b"GIF87a", b"GIF89a")),
    }
    check = signatures.get(content_type)
    if check is not None:
        if not check(data):
            raise AdapterError("File signature does not match the declared content type")
        return
    if content_type in {"text/plain", "text/csv", "text/markdown", "application/json"}:
        try:
            data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise AdapterError("Text media must be valid UTF-8") from None


class EncryptedArtifactStore:
    """Store private binary artifacts encrypted at rest and scoped to owner/chat.

    The caller must provide a 256-bit key from a secret manager. The database only
    stores metadata, nonce and ciphertext file reference; the original Telegram
    file identifier is not accepted or stored.
    """

    def __init__(
        self,
        root_dir: str | Path,
        database_path: str | Path,
        encryption_key: bytes,
        *,
        ttl_seconds: int = 86_400,
        max_artifacts: int = 1_000,
        max_total_bytes: int = 256 * 1024 * 1024,
        clock=time.time,
    ) -> None:
        if not isinstance(encryption_key, bytes) or len(encryption_key) != 32:
            raise ValueError("Artifact encryption key must be exactly 32 bytes")
        if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, int) or not 60 <= ttl_seconds <= 2_592_000:
            raise ValueError("Artifact TTL must be between 60 seconds and 30 days")
        if isinstance(max_artifacts, bool) or not isinstance(max_artifacts, int) or not 1 <= max_artifacts <= 100_000:
            raise ValueError("Artifact count limit must be between 1 and 100000")
        if isinstance(max_total_bytes, bool) or not isinstance(max_total_bytes, int) or not MAX_ARTIFACT_BYTES <= max_total_bytes <= 10 * 1024 * 1024 * 1024:
            raise ValueError("Artifact total byte limit must be between 20 MiB and 10 GiB")
        self.root_dir = Path(root_dir).expanduser().resolve()
        self.database_path = Path(database_path).expanduser().resolve()
        self.root_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.root_dir, 0o700)
        except OSError:
            raise RuntimeError("Could not restrict artifact storage directory permissions") from None
        self._aesgcm = AESGCM(encryption_key)
        self.ttl_seconds = ttl_seconds
        self.max_artifacts = max_artifacts
        self.max_total_bytes = max_total_bytes
        self._clock = clock
        self._lock = threading.RLock()
        with self._connection() as connection:
            try:
                os.chmod(self.database_path, 0o600)
            except OSError:
                raise RuntimeError("Could not restrict artifact metadata database permissions") from None
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS private_artifacts (
                    artifact_ref TEXT PRIMARY KEY,
                    owner_user_id INTEGER NOT NULL,
                    chat_id INTEGER NOT NULL,
                    media_kind TEXT NOT NULL,
                    content_type TEXT NOT NULL,
                    file_name TEXT,
                    size_bytes INTEGER NOT NULL,
                    sha256 TEXT NOT NULL,
                    width INTEGER,
                    height INTEGER,
                    duration_seconds REAL,
                    nonce BLOB NOT NULL,
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_private_artifacts_owner_chat "
                "ON private_artifacts(owner_user_id, chat_id, expires_at)"
            )
            connection.commit()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=15)
        connection.row_factory = sqlite3.Row
        return connection

    @contextmanager
    def _connection(self):
        connection = self._connect()
        try:
            yield connection
        finally:
            connection.close()

    @staticmethod
    def _aad(metadata: dict[str, Any]) -> bytes:
        fields = (
            metadata["artifact_ref"],
            str(metadata["owner_user_id"]),
            str(metadata["chat_id"]),
            metadata["media_kind"],
            metadata["content_type"],
            str(metadata["size_bytes"]),
            metadata["sha256"],
            str(metadata["created_at"]),
            str(metadata["expires_at"]),
        )
        return "|".join(fields).encode("utf-8")

    def _artifact_path(self, artifact_ref: str) -> Path:
        if not isinstance(artifact_ref, str) or not ARTIFACT_REF_PATTERN.fullmatch(artifact_ref):
            raise AdapterError("Artifact reference is invalid")
        return self.root_dir / f"{artifact_ref}.blob"

    def create(
        self,
        *,
        owner_user_id: int,
        chat_id: int,
        media_kind: str,
        content_type: str,
        data: bytes,
        file_name: str | None = None,
        width: int | None = None,
        height: int | None = None,
        duration_seconds: float | None = None,
    ) -> dict[str, Any]:
        owner_user_id = _positive_id(owner_user_id, "owner_user_id")
        chat_id = _positive_id(chat_id, "chat_id")
        if not isinstance(data, bytes) or not data or len(data) > min(MAX_ARTIFACT_BYTES, MAX_FILE_BYTES * 2):
            raise AdapterError("Artifact must be non-empty bytes no larger than 20 MiB")
        if not isinstance(media_kind, str) or not isinstance(content_type, str):
            raise AdapterError("Media kind and content type must be strings")
        if file_name is not None and (
            not isinstance(file_name, str) or not file_name or len(file_name) > 255
            or "/" in file_name or "\\" in file_name or file_name in {".", ".."}
        ):
            raise AdapterError("File name must be a plain name")
        _validate_signature(content_type.lower(), data)

        artifact_ref = secrets.token_urlsafe(24)
        nonce = secrets.token_bytes(12)
        created_at = int(self._clock())
        expires_at = created_at + self.ttl_seconds
        metadata = {
            "contract_version": "media-attachment-ref.v1",
            "artifact_ref": artifact_ref,
            "media_kind": media_kind,
            "content_type": content_type.lower(),
            "size_bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "owner_user_id": owner_user_id,
            "chat_id": chat_id,
            "file_name": file_name,
            "width": width,
            "height": height,
            "duration_seconds": duration_seconds,
        }
        validate_attachment_ref(metadata)
        aad_metadata = {
            "artifact_ref": artifact_ref,
            "owner_user_id": owner_user_id,
            "chat_id": chat_id,
            "media_kind": media_kind,
            "content_type": content_type.lower(),
            "size_bytes": len(data),
            "sha256": metadata["sha256"],
            "created_at": created_at,
            "expires_at": expires_at,
        }
        ciphertext = self._aesgcm.encrypt(nonce, data, self._aad(aad_metadata))
        path = self._artifact_path(artifact_ref)
        temp_path: Path | None = None
        with self._lock:
            try:
                with self._connect() as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    count, stored_bytes = connection.execute(
                        "SELECT COUNT(*), COALESCE(SUM(size_bytes), 0) "
                        "FROM private_artifacts WHERE expires_at > ?",
                        (created_at,),
                    ).fetchone()
                    if count >= self.max_artifacts:
                        raise AdapterError("Private artifact storage capacity reached: object-count limit")
                    if stored_bytes + len(data) > self.max_total_bytes:
                        raise AdapterError("Private artifact storage capacity reached: total byte limit")
                    with tempfile.NamedTemporaryFile(
                        mode="wb",
                        dir=self.root_dir,
                        prefix=".artifact-",
                        suffix=".tmp",
                        delete=False,
                    ) as temporary:
                        temp_path = Path(temporary.name)
                        os.chmod(temp_path, 0o600)
                        temporary.write(ciphertext)
                        temporary.flush()
                        os.fsync(temporary.fileno())
                    os.replace(temp_path, path)
                    connection.execute(
                        """
                        INSERT INTO private_artifacts (
                            artifact_ref, owner_user_id, chat_id, media_kind,
                            content_type, file_name, size_bytes, sha256,
                            width, height, duration_seconds, nonce,
                            created_at, expires_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            artifact_ref, owner_user_id, chat_id, media_kind,
                            content_type.lower(), file_name, len(data), metadata["sha256"],
                            width, height, duration_seconds, nonce, created_at, expires_at,
                        ),
                    )
                    connection.commit()
            except Exception:
                if temp_path is not None:
                    temp_path.unlink(missing_ok=True)
                path.unlink(missing_ok=True)
                raise
        return metadata

    def get(self, artifact_ref: str, *, owner_user_id: int, chat_id: int) -> tuple[bytes, dict[str, Any]]:
        owner_user_id = _positive_id(owner_user_id, "owner_user_id")
        chat_id = _positive_id(chat_id, "chat_id")
        path = self._artifact_path(artifact_ref)
        with self._lock, self._connection() as connection:
            row = connection.execute(
                """
                SELECT * FROM private_artifacts
                WHERE artifact_ref=? AND owner_user_id=? AND chat_id=?
                """,
                (artifact_ref, owner_user_id, chat_id),
            ).fetchone()
            if row is None:
                raise AdapterError("Artifact was not found or is outside the authorized scope")
            now = int(self._clock())
            if int(row["expires_at"]) <= now:
                self._delete_row(connection, artifact_ref)
                path.unlink(missing_ok=True)
                raise AdapterError("Artifact has expired")
            metadata = {
                "artifact_ref": row["artifact_ref"],
                "owner_user_id": row["owner_user_id"],
                "chat_id": row["chat_id"],
                "media_kind": row["media_kind"],
                "content_type": row["content_type"],
                "size_bytes": row["size_bytes"],
                "sha256": row["sha256"],
                "created_at": row["created_at"],
                "expires_at": row["expires_at"],
            }
            try:
                ciphertext = path.read_bytes()
                plaintext = self._aesgcm.decrypt(row["nonce"], ciphertext, self._aad(metadata))
            except (OSError, InvalidTag):
                raise AdapterError("Artifact integrity verification failed") from None
            if len(plaintext) != row["size_bytes"] or not hmac.compare_digest(
                hashlib.sha256(plaintext).hexdigest(), row["sha256"]
            ):
                raise AdapterError("Artifact integrity verification failed")
            reference = {
                "contract_version": "media-attachment-ref.v1",
                "artifact_ref": row["artifact_ref"],
                "media_kind": row["media_kind"],
                "content_type": row["content_type"],
                "size_bytes": row["size_bytes"],
                "sha256": row["sha256"],
                "owner_user_id": row["owner_user_id"],
                "chat_id": row["chat_id"],
                "file_name": row["file_name"],
                "width": row["width"],
                "height": row["height"],
                "duration_seconds": row["duration_seconds"],
            }
            validate_attachment_ref(reference)
            return plaintext, reference

    def _delete_row(self, connection: sqlite3.Connection, artifact_ref: str) -> bool:
        cursor = connection.execute(
            "DELETE FROM private_artifacts WHERE artifact_ref=?",
            (artifact_ref,),
        )
        connection.commit()
        return cursor.rowcount > 0

    def delete(self, artifact_ref: str, *, owner_user_id: int, chat_id: int) -> bool:
        owner_user_id = _positive_id(owner_user_id, "owner_user_id")
        chat_id = _positive_id(chat_id, "chat_id")
        path = self._artifact_path(artifact_ref)
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT 1 FROM private_artifacts WHERE artifact_ref=? AND owner_user_id=? AND chat_id=?",
                (artifact_ref, owner_user_id, chat_id),
            ).fetchone()
            if row is None:
                return False
            deleted = self._delete_row(connection, artifact_ref)
            if deleted:
                path.unlink(missing_ok=True)
            return deleted

    def cleanup_expired(self) -> int:
        now = int(self._clock())
        with self._lock, self._connect() as connection:
            rows = connection.execute(
                "SELECT artifact_ref FROM private_artifacts WHERE expires_at <= ?",
                (now,),
            ).fetchall()
            count = 0
            for row in rows:
                artifact_ref = row["artifact_ref"]
                self._delete_row(connection, artifact_ref)
                self._artifact_path(artifact_ref).unlink(missing_ok=True)
                count += 1
            return count
