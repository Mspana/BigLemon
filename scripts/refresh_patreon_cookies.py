"""
Standalone helper to verify Patreon cookie extraction.
Run this when you see 403s to see which browser is being read and which cookies were found.
"""

import json
import sys
import logging
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from patreon_auth import load_patreon_cookies, PatreonAuthError


def _redact(value: str) -> str:
    s = str(value)
    return f"...{s[-6:]}" if len(s) > 6 else "***"


def main():
    print("=" * 60)
    print("  Patreon Cookie Refresh — Lemonade Stand Archiver")
    print("=" * 60)
    print()

    logging.basicConfig(level=logging.INFO, format="%(message)s")

    config_path = sys.argv[1] if len(sys.argv) > 1 else "config.json"
    try:
        with open(config_path) as f:
            config = json.load(f)
    except FileNotFoundError:
        print(f"Config file not found: {config_path}")
        return 1
    except json.JSONDecodeError as e:
        print(f"Invalid JSON in {config_path}: {e}")
        return 1

    patreon_cfg = config.get("patreon")
    if not patreon_cfg:
        print(f"Missing 'patreon' section in {config_path}")
        return 1

    print(f"cookie_source: {patreon_cfg.get('cookie_source', 'auto')}")
    print()

    try:
        cookies = load_patreon_cookies(patreon_cfg)
    except PatreonAuthError as e:
        print()
        print("=" * 60)
        print("FAILED")
        print("=" * 60)
        print(str(e))
        return 1

    print()
    print("=" * 60)
    print("SUCCESS — cookies found:")
    for name in sorted(cookies):
        print(f"  {name}: {_redact(cookies[name])}")
    print("=" * 60)
    return 0


if __name__ == "__main__":
    sys.exit(main())
