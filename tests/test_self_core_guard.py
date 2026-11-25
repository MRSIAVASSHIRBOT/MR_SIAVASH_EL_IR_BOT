from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class SelfCoreGuardTests(unittest.TestCase):
    def test_import_is_inert_and_does_not_load_telethon(self):
        code = (
            f"import sys; sys.path.insert(0, {str(ROOT)!r}); "
            "import self_core; "
            "assert 'telethon' not in sys.modules; "
            "assert self_core.get_engine() is None"
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            result = subprocess.run(
                [sys.executable, "-c", code],
                cwd=temp_dir,
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "")
            self.assertEqual(result.stderr, "")
            self.assertFalse((Path(temp_dir) / "data").exists())

    def test_engine_activation_fails_before_creating_files_or_network_clients(self):
        code = (
            f"import sys; sys.path.insert(0, {str(ROOT)!r}); "
            "import self_core; "
            "try:\n"
            " self_core.build_engine(1, 'api-hash', 'session', 'data/self.db', [1], 'owner')\n"
            "except self_core.SelfCoreDisabledError as exc:\n"
            " assert 'disabled' in str(exc).lower()\n"
            "else:\n"
            " raise AssertionError('legacy user-session engine unexpectedly activated')"
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            result = subprocess.run(
                [sys.executable, "-c", code],
                cwd=temp_dir,
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse((Path(temp_dir) / "data").exists())


if __name__ == "__main__":
    unittest.main()
