import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path


class BotUpgrade(unittest.TestCase):
    def test_upgrade(self):
        script = Path(__file__).resolve().parents[1] / "tools/update_bot.py"
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)

            def git(*args):
                return subprocess.check_output(
                    ["git", "-c", "user.name=Test", "-c", "user.email=test@example.org", *args],
                    cwd=root, text=True,
                ).strip()

            def run():
                return subprocess.run(
                    [sys.executable, str(script)], cwd=root, capture_output=True, text=True,
                    env={**os.environ, "Token": "fixture", "ADMIN_CHAT_ID": "1",
                         "SHOP_TESTERS": "", "WEB_USERS_DB_PATH": "", "WEB_EQUIPMENT_DB_PATH": "",
                         "USERS_DB_PATH": str(root / "users.db"),
                         "EQUIPMENT_DB_PATH": str(root / "medical_device.db")},
                )

            git("init", "-b", "main")
            with closing(sqlite3.connect(root / "medical_device.db")) as db:
                db.execute("CREATE TABLE information(name TEXT)")
            git("add", "medical_device.db")
            git("commit", "-m", "base")
            old = git("rev-parse", "HEAD")
            (root / "app.py").write_text("pass")
            git("add", "app.py")
            git("commit", "-m", "code")
            git("update-ref", "refs/remotes/origin/main", "HEAD")
            git("reset", "--hard", old)
            self.assertNotEqual(run().returncode, 0)
            self.assertFalse((root / "users.db").exists())
            with closing(sqlite3.connect(root / "users.db")) as db:
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("CREATE TABLE users(user_id INTEGER)")
                db.execute("INSERT INTO users VALUES(42)")
                db.commit()
                result = run()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue((root / "app.py").exists())
                backup = next(root.glob("backups/*/users.db"))
                with closing(sqlite3.connect(backup)) as copy:
                    self.assertEqual(copy.execute("SELECT * FROM users").fetchall(), [(42,)])
            with closing(sqlite3.connect(root / "medical_device.db")) as db:
                db.execute("CREATE TABLE extra(id INTEGER)")
            git("commit", "-am", "equipment")
            git("update-ref", "refs/remotes/origin/main", "HEAD")
            git("reset", "--hard", "HEAD~1")
            self.assertIn("live database", run().stderr)
            self.assertNotEqual(git("rev-parse", "HEAD"), git("rev-parse", "origin/main"))
