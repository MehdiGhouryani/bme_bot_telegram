"""Shared matching rules for catalog labels and SQLite text."""

import re

_LETTERS = str.maketrans("يكى٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "یکی01234567890123456789")
_MARKS = re.compile(r"[\u0640\u064b-\u065f\u0670]")
_SPACES = re.compile(r"[\s\u200c\u200d]+")


def search_key(text: str) -> str:
    return _SPACES.sub(" ", _MARKS.sub("", text.translate(_LETTERS))).strip().casefold()
