"""Aggregate process-local HTTP timings and allowlisted operational data."""
import json
import shutil
from pathlib import Path
import time
from collections import deque
from math import ceil

_samples = deque(maxlen=1000)


def record(status, elapsed):
    _samples.append((status, round(elapsed)))


def host_stats():
    def cpu_sample():
        with open("/proc/stat") as stream:
            ticks = [int(n) for n in stream.readline().split()[1:9]]
        return sum(ticks), sum(ticks[3:5])

    try:
        total, idle = cpu_sample()
        values = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, _, value = line.partition(":")
            if key in ("MemTotal", "MemAvailable"):
                values[key] = int(value.split()[0])
        memory = round(100 * (1 - values["MemAvailable"] / values["MemTotal"]))
        time.sleep(.15)
        end, rest = cpu_sample()
        return round(100 * (1 - (rest - idle) / (end - total))), memory
    except (OSError, KeyError, IndexError, ZeroDivisionError, ValueError):
        return None, None


def wal_size(path):
    try:
        return Path(str(path) + "-wal").stat().st_size // 1024
    except FileNotFoundError:
        return 0
    except OSError:
        return None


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
    cpu, memory = host_stats()
    return {
        "cpu": cpu,
        "memory": memory,
        "users_wal_kib": wal_size(config.users_db_path),
        "equipment_wal_kib": wal_size(config.equipment_db_path),
        "sample": len(samples),
        "errors": sum(status >= 500 for status, _ in samples),
        "p95": timings[ceil(len(samples) * .95) - 1] if samples else None,
        "free_mib": min(volumes) if volumes else None,
        "bot": pulse,
        "restore": restore,
    }
