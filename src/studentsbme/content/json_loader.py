# src/studentsbme/content/json_loader.py
#
# خواندن محتوای JSON با مسیر صریح و بدون وابستگی به CWD، تنظیمات ربات،
# Telegram یا framework وب. انتخاب مسیر و سیاست cache متعلق به caller است.

import json
from pathlib import Path
from typing import Any


def load_json_file(path: str | Path) -> Any:
    """Read UTF-8 JSON from an explicitly supplied file path."""
    source = Path(path)
    with source.open(encoding="utf-8") as file:
        return json.load(file)


__all__ = ["load_json_file"]
