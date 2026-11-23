"""Deprecated legacy Telegram server.

The historical implementation collected highly sensitive data and exposed
network-facing features that are not part of the supported bot. This module
is intentionally inert. The supported entrypoints are bot.py and the
Cloudflare Worker/Bridge documented in README.md.

The former implementation remains available only in Git history; it must not
be restored or executed.
"""

from __future__ import annotations

import sys


def main() -> int:
    """Refuse to start the retired legacy server without side effects."""
    print(
        "The legacy bot_server.py entrypoint is disabled. "
        "Use the supported bot.py or Cloudflare Bridge runtime.",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
