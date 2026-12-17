"""Run one bounded local trial batch per scheduler invocation."""

import json
import sqlite3
from time import monotonic

from studentsbme.infrastructure.shop_notices import process
from .settings import WebSettings


def main():
    settings = WebSettings.from_env()
    path = settings.users_db_path.resolve()
    start = monotonic()
    if path == settings.equipment_db_path.resolve():
        raise SystemExit("shop_worker: separate databases required")
    try:
        counts = process(path)
    except sqlite3.Error:
        raise SystemExit("shop_worker: check database and migration v5") from None
    print(json.dumps({"job": "shop_trial", "ms": round((monotonic() - start) * 1000), **counts}))


if __name__ == "__main__":
    main()
