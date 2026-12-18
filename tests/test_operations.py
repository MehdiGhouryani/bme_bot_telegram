import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]


def test_private_restore_drill_reports_partial_failure(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "deploy"))
    monkeypatch.syspath_prepend(str(ROOT))
    from daily import run
    from bme_bot.utils.db_backup import create_backup
    import sqlite3

    users = tmp_path / "users.db"
    with sqlite3.connect(users) as db:
        db.execute("CREATE TABLE users(user_id INTEGER)")
    cfg = SimpleNamespace(users_db_path=users, equipment_db_path=tmp_path / "absent.db")
    directory = tmp_path / "daily"
    assert not run(cfg, directory, create_backup)
    assert json.loads((directory / "restore.json").read_text())["users"] is False
    assert not cfg.equipment_db_path.exists()
    assert list(directory.glob("users-*.db.gz"))


def test_pulse_expiry(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(ROOT / "deploy"))
    import watch

    pulse = tmp_path / "pulse"
    assert not watch.responsive("bot", pulse)
    pulse.touch()
    assert watch.responsive("bot", pulse)
    os.utime(pulse, (10, 10))
    assert not watch.responsive("bot", pulse)


def test_service_locks_block_setup_and_duplicates(tmp_path):
    import fcntl

    deploy = tmp_path / "deploy"
    deploy.mkdir()
    script = deploy / "run.sh"
    script.write_bytes((ROOT / "deploy/run.sh").read_bytes())
    with (tmp_path / ".stack.lock").open("a") as stack, (tmp_path / ".stack.bot.lock").open("a") as bot:
        fcntl.flock(stack, fcntl.LOCK_SH)
        fcntl.flock(bot, fcntl.LOCK_EX)
        for mode, msg in [("check", "stack=locked"), ("bot", "service=locked")]:
            result = subprocess.run(["bash", str(script), mode], capture_output=True, text=True)
            assert result.returncode == 1 and msg in result.stdout


def test_monitor_sends_only_changes_and_recovery(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "deploy"))
    import monitor

    sent = []
    monkeypatch.setattr(monitor, "notify", lambda issues, recipient: sent.append(issues))
    state = tmp_path / "state"
    for issues in (set(), {"bot"}, {"bot"}, {"api", "web"}, set(), set()):
        assert monitor.report(issues, state, "ops@example.org") == bool(issues)
    assert sent == [{"bot"}, {"api", "web"}, set()]
    assert monitor.public_checks("http://example.org") == {"domain"}


def test_monitor_fresh_and_stale_checks(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "deploy"))
    import monitor

    monkeypatch.setattr(monitor, "ROOT", tmp_path)
    monkeypatch.setattr(monitor.shutil, "disk_usage", lambda _: SimpleNamespace(total=10**10, free=10**9))
    folder = tmp_path / "backups/daily"
    folder.mkdir(parents=True)
    assert monitor.local_checks({}) == {"restore", "bot"}
    (tmp_path / ".stack-pulse").touch()
    (folder / "restore.json").write_text(json.dumps(dict(
        users=True, equipment=True, checked=monitor.time.time())))
    assert monitor.local_checks({}) == set()


def test_offsite_only_receives_verified_pair(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "deploy"))
    monkeypatch.syspath_prepend(str(ROOT))
    from daily import run

    cfg = SimpleNamespace(users_db_path="one", equipment_db_path="two")
    sent = []

    def create(path, *args, **kwargs):
        return path + ".gz"

    assert not run(cfg, tmp_path, create, lambda path, kind: {"ok": kind == "users"}, sent.append)
    assert not sent
    assert run(cfg, tmp_path, create, lambda path, kind: {"ok": True}, sent.append)
    assert sent == [["one.gz", "two.gz"]]
