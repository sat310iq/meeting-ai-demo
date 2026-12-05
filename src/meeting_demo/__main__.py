"""Allow `python -m meeting_demo.<module>` via package entry helpers.

Prefer explicit module runs:
  python -m meeting_demo.fetch
  python -m meeting_demo.preprocess
"""

from __future__ import annotations

import sys


def main() -> None:
    print(
        "Use: python -m meeting_demo.fetch | python -m meeting_demo.preprocess",
        file=sys.stderr,
    )
    raise SystemExit(2)


if __name__ == "__main__":
    main()
