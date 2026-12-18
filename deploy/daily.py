"""Additional private, local snapshots independent of Telegram delivery."""
import json
import os
import time
from pathlib import Path

from stack import ROOT, configure
from tools.verify_db_backups import verify_database_backup


def run(cfg, folder, create, verify=verify_database_backup):
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    results = {}
    for kind, path in (("users", cfg.users_db_path), ("equipment", cfg.equipment_db_path)):
        try:
            archive = create(str(path), str(folder), 14, prefix=kind + "-")
            results[kind] = bool(verify(archive, kind)["ok"])
        except Exception as exc:
            print(f"backup={kind} failure={type(exc).__name__}", flush=True)
            results[kind] = False
    tmp = folder / ".restore.tmp"
    tmp.write_text(json.dumps(dict(results, checked=int(time.time()))))
    tmp.replace(folder / "restore.json")
    return all(results.values())


if __name__ == "__main__":
    os.umask(0o077)
    cfg = configure()
    from bme_bot.utils.db_backup import create_backup

    folder = Path(os.environ.get("BACKUP_DIR") or ROOT / "backups") / "daily"
    if not run(cfg, folder, create_backup):
        raise SystemExit("daily restore check failed")
