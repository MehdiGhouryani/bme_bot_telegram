"""Aggregate process-local HTTP timings and allowlisted operational data."""
import json
import shutil
import time
from collections import deque
from math import ceil

_samples = deque(maxlen=1000)


def record(status, elapsed):
    _samples.append((status, round(elapsed)))


def snapshot(config):
    samples = list(_samples)
    timings = sorted(ms for _, ms in samples)
    root = config.project_root
    folder = config.daily_backup_dir or root / "backups" / "daily"
    restore = None
    try:
        data = json.loads((folder / "restore.json").read_text())
        if isinstance(data, dict) and type(data.get("checked")) is int:
            age = int(time.time()) - data["checked"]
            if 0 <= age <= 10**9:
                restore = dict(age=age, users=data.get("users") is True,
                               equipment=data.get("equipment") is True)
    except (OSError, ValueError):
        pass
    try:
        pulse = 0 <= time.time() - (root / ".stack-pulse").stat().st_mtime <= 30
    except OSError:
        pulse = None
    volumes = []
    for path in (config.users_db_path, config.equipment_db_path):
        try:
            volumes.append(shutil.disk_usage(path.parent).free // 1048576)
        except OSError:
            pass
    return {
        "sample": len(samples),
        "errors": sum(status >= 500 for status, _ in samples),
        "p95": timings[ceil(len(samples) * .95) - 1] if samples else None,
        "free_mib": min(volumes) if volumes else None,
        "bot": pulse,
        "restore": restore,
    }
