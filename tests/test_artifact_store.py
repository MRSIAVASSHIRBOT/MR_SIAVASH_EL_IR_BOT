from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from adapters.artifact_store import EncryptedArtifactStore
from adapters.toolkit import AdapterError


class EncryptedArtifactStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.now = [1_000]
        self.store = EncryptedArtifactStore(
            self.root / "private",
            self.root / "metadata.sqlite3",
            b"k" * 32,
            ttl_seconds=60,
            max_artifacts=10,
            clock=lambda: self.now[0],
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_create_and_read_is_encrypted_and_owner_chat_scoped(self) -> None:
        source = b"\x89PNG\r\n\x1a\nprivate-image"
        reference = self.store.create(
            owner_user_id=123,
            chat_id=456,
            media_kind="photo",
            content_type="image/png",
            data=source,
            file_name="image.png",
        )
        self.assertNotIn(source, (self.root / "private" / f"{reference['artifact_ref']}.blob").read_bytes())
        payload, restored_reference = self.store.get(reference["artifact_ref"], owner_user_id=123, chat_id=456)
        self.assertEqual(payload, source)
        self.assertEqual(restored_reference, reference)
        with self.assertRaisesRegex(AdapterError, "authorized scope"):
            self.store.get(reference["artifact_ref"], owner_user_id=999, chat_id=456)

    def test_rejects_mime_signature_mismatch_and_invalid_size(self) -> None:
        with self.assertRaisesRegex(AdapterError, "signature"):
            self.store.create(
                owner_user_id=1,
                chat_id=1,
                media_kind="photo",
                content_type="image/png",
                data=b"not a PNG",
            )
        with self.assertRaises((AdapterError, ValueError)):
            self.store.create(
                owner_user_id=0,
                chat_id=1,
                media_kind="photo",
                content_type="image/png",
                data=b"\x89PNG\r\n\x1a\nx",
            )

    def test_expiry_deletion_and_capacity_are_enforced(self) -> None:
        first = self.store.create(
            owner_user_id=1, chat_id=1, media_kind="photo",
            content_type="image/png", data=b"\x89PNG\r\n\x1a\none",
        )
        self.now[0] = 1_061
        with self.assertRaisesRegex(AdapterError, "expired"):
            self.store.get(first["artifact_ref"], owner_user_id=1, chat_id=1)
        self.assertEqual(self.store.cleanup_expired(), 0)

        self.now[0] = 2_000
        refs = []
        for index in range(10):
            refs.append(self.store.create(
                owner_user_id=1, chat_id=1, media_kind="photo",
                content_type="image/png", data=b"\x89PNG\r\n\x1a\n" + str(index).encode(),
            ))
        with self.assertRaisesRegex(AdapterError, "capacity"):
            self.store.create(
                owner_user_id=1, chat_id=1, media_kind="photo",
                content_type="image/png", data=b"\x89PNG\r\n\x1a\nextra",
            )
        self.assertTrue(self.store.delete(refs[0]["artifact_ref"], owner_user_id=1, chat_id=1))
        self.assertFalse(self.store.delete(refs[0]["artifact_ref"], owner_user_id=1, chat_id=1))

    def test_total_storage_byte_quota_is_enforced(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = EncryptedArtifactStore(
                root / "artifacts",
                root / "metadata.sqlite3",
                b"q" * 32,
                max_total_bytes=20 * 1024 * 1024,
            )
            data = b"\x89PNG\r\n\x1a\n" + b"x" * (11 * 1024 * 1024)
            store.create(
                owner_user_id=1,
                chat_id=1,
                media_kind="photo",
                content_type="image/png",
                data=data,
            )
            with self.assertRaisesRegex(AdapterError, "total byte limit"):
                store.create(
                    owner_user_id=1,
                    chat_id=1,
                    media_kind="photo",
                    content_type="image/png",
                    data=data,
                )

    def test_ciphertext_tampering_is_rejected(self) -> None:
        reference = self.store.create(
            owner_user_id=1, chat_id=2, media_kind="photo",
            content_type="image/png", data=b"\x89PNG\r\n\x1a\nsecure",
        )
        blob = self.root / "private" / f"{reference['artifact_ref']}.blob"
        ciphertext = bytearray(blob.read_bytes())
        ciphertext[-1] ^= 0xFF
        blob.write_bytes(ciphertext)
        with self.assertRaisesRegex(AdapterError, "integrity"):
            self.store.get(reference["artifact_ref"], owner_user_id=1, chat_id=2)


if __name__ == "__main__":
    unittest.main()
