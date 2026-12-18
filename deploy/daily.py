"""Additional private, local snapshots independent of Telegram delivery."""
import json
import os
import time
import subprocess
from pathlib import Path

from stack import ROOT, configure
from tools.verify_db_backups import verify_database_backup


def offsite(archives):
    # Opt in via the backup service environment only. Never send extra files.
    subprocess.run(
        ["restic", "backup", "--quiet", "--tag", "studentsbme", "--", *archives],
        check=True, timeout=900, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def run(cfg, folder, create, verify=verify_database_backup, upload=None):
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    results = {}
    archives = []
    for kind, path in (("users", cfg.users_db_path), ("equipment", cfg.equipment_db_path)):
        try:
            archive = create(str(path), str(folder), 14, prefix=kind + "-")
            archives.append(archive)
            results[kind] = bool(verify(archive, kind)["ok"])
        except Exception as exc:
            print(f"backup={kind} failure={type(exc).__name__}", flush=True)
            results[kind] = False
    if upload:
        copied = False
        if all(results.values()):
            try:
                upload(archives)
                copied = True
            except (OSError, subprocess.SubprocessError) as exc:
                print(f"offsite=failure type={type(exc).__name__}", flush=True)
        results["offsite"] = copied
    tmp = folder / ".restore.tmp"
    tmp.write_text(json.dumps(dict(results, checked=int(time.time()))))
    tmp.replace(folder / "restore.json")
    return all(results.values())


if __name__ == "__main__":
    os.umask(0o077)
    upload = offsite if os.environ.get("BME_OFFSITE") == "1" else None
    cfg = configure()
    from bme_bot.utils.db_backup import create_backup

    folder = Path(os.environ.get("BACKUP_DIR") or ROOT / "backups") / "daily"
    if not run(cfg, folder, create_backup, upload=upload):
        raise SystemExit("daily restore check failed")
