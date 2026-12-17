"""Offline upgrade guard for an existing bot. Run from the repository root."""
import os
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path

from dotenv import dotenv_values
from create_readonly_sqlite_snapshot import create_readonly_snapshot


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def snapshot_pair(root, env, destination, changed):
    sources = []
    for key, name in (("USERS_DB_PATH", "users.db"), ("EQUIPMENT_DB_PATH", "medical_device.db")):
        path = Path(env.get(key, str(root / name)))
        require(path.is_absolute() and path.is_file(), f"check {key} (absolute existing file)")
        require(os.access(path, os.W_OK) and os.access(path.parent, os.W_OK), f"permissions {key}")
        web = env.get("WEB_" + key)
        if web:
            require((root / web).samefile(path), f"WEB_{key} mismatch")
        sources.append(path)
    require(not sources[0].samefile(sources[1]), "database collision")
    for path in sources:
        for location in (path.absolute(), path.resolve()):
            for item in changed:
                target = root / item
                require(target != location and target not in location.parents
                        and not (target.exists() and target.samefile(location)),
                        "update touches live database; use separate release")
    for source, name, table in zip(sources, ("users.db", "medical_device.db"), ("users", "information")):
        copy = create_readonly_snapshot(str(source), str(destination / name))
        with closing(sqlite3.connect(copy.as_uri() + "?mode=ro", uri=True)) as db:
            require(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "integrity")
            db.execute(f"SELECT 1 FROM {table} LIMIT 1")


def main():
    root = Path.cwd()
    require(git("rev-parse", "--show-toplevel") == str(root), "run from repository root")
    require(git("branch", "--show-current") == "main", "expected main")
    old = git("rev-parse", "HEAD")
    new = git("rev-parse", "origin/main")
    git("merge-base", "--is-ancestor", old, new)
    for args in ([], ["--cached"]):
        dirty = git("diff", *args, "--name-only")
        require(not dirty or (not args and dirty == "medical_device.db"), "review local edits")
    changed = git("diff", "--no-renames", "--name-only", old, new).splitlines()
    require(".env" not in changed and not git("ls-files", ".env"), "check tracked environment")
    env = {**dotenv_values(root / ".env"), **os.environ}
    require(env.get("Token") and env.get("ADMIN_CHAT_ID"), "check Token and ADMIN_CHAT_ID")
    require(not env.get("SHOP_TESTERS"), "disable SHOP_TESTERS for public bot")
    base = root / "backups"
    require(not base.is_symlink(), "check backup directory")
    base.mkdir(mode=0o700, exist_ok=True)
    backup = Path(tempfile.mkdtemp(prefix=old[:12] + "-", dir=base))
    snapshot_pair(root, env, backup, changed)
    print(f"backup={backup} old={old} target={new}", flush=True)
    require(git("rev-parse", "HEAD") == old, "HEAD changed")
    subprocess.run(["git", "merge", "--ff-only", "--no-overwrite-ignore", new], check=True)
    print("code=updated restart=pending")


if __name__ == "__main__":
    try:
        main()
    except ValueError as exc:
        sys.exit(f"blocked: {exc}")
    except (OSError, sqlite3.Error, subprocess.CalledProcessError, RuntimeError) as exc:
        sys.exit(f"blocked: {type(exc).__name__}")
