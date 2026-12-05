"""Controlled CLI for validating or rotating encrypted AI provider credentials."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path
import sys

from bme_bot import config
from bme_bot.services.ai_secret_store import (
    SecretStoreError,
    rotate_provider_credentials,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Validate stored provider secrets or rotate them to the active key version."
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="apply the atomic rotation (default is a read/verify-only dry run)",
    )
    args = parser.parse_args()

    if not Path(config.USERS_DB_PATH).is_file():
        print("users.db was not found; no database was changed.", file=sys.stderr)
        return 2

    dry_run = not args.apply
    try:
        changed = asyncio.run(rotate_provider_credentials(dry_run=dry_run))
    except SecretStoreError as exc:
        print(f"Rotation aborted: {exc}. No credential changes were committed.", file=sys.stderr)
        return 2
    except Exception as exc:
        print(
            f"Rotation aborted ({type(exc).__name__}). No credential changes were committed.",
            file=sys.stderr,
        )
        return 2

    if dry_run:
        print(
            f"Dry run passed. {changed} credential(s) are eligible for rotation; "
            "no database values were changed."
        )
    else:
        print(
            f"Rotation committed. {changed} credential(s) were re-encrypted. "
            "Keep previous master keys until backup restoration is verified."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
