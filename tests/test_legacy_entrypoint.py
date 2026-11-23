from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LEGACY_ENTRYPOINT = ROOT / "bot_server.py"


class LegacyEntrypointSafetyTests(unittest.TestCase):
    def test_direct_execution_refuses_to_start_without_side_effects(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            result = subprocess.run(
                [sys.executable, str(LEGACY_ENTRYPOINT)],
                cwd=temp_dir,
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )

            self.assertEqual(result.returncode, 2)
            self.assertIn("disabled", result.stderr.lower())
            self.assertFalse((Path(temp_dir) / "data").exists())

    def test_import_is_inert(self):
        import_code = f"import sys; sys.path.insert(0, {str(ROOT)!r}); import bot_server"
        with tempfile.TemporaryDirectory() as temp_dir:
            result = subprocess.run(
                [sys.executable, "-c", import_code],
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


if __name__ == "__main__":
    unittest.main()
