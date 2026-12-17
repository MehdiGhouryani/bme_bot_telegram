import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path


def snapshot(path, prefix):
    backup = None
    if path.exists():
        with tempfile.NamedTemporaryFile(
            dir=path.parent, prefix=prefix, suffix=".bak", delete=False
        ) as file:
            backup = Path(file.name)
        with closing(sqlite3.connect(path)) as source, closing(sqlite3.connect(backup)) as target:
            source.backup(target)
            if target.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise RuntimeError("backup failed")
    return backup
