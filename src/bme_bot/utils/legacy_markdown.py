"""تبدیل متن Rich Markdown (تیتر ##، جدول، **bold**) به Markdown قدیمی تلگرام.

fallback مسیر Rich: اگر sendRichMessage/editRich رد شد، متن خام Rich نباید با
parse_mode=Markdown فرستاده شود (``##``، ``|---|`` و ``**`` در Markdown قدیمی
خطای parse یا نمایش خراب می‌دهند، و متن بلند از ۴۰۹۶ کاراکتر رد می‌شود).
"""
from __future__ import annotations

import re

from .text_chunking import split_into_chunks, utf16_len

LEGACY_LIMIT = 4096
_HEADING = re.compile(r"^#{1,6}\s+(.*)$")
_TABLE_SEP = re.compile(r"^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?$")
_BOLD2 = re.compile(r"\*\*(.+?)\*\*")
_SPECIAL = re.compile(r"([_`\[])")


def _clean_inline(s: str) -> str:
    """** → * و escape کاراکترهای خاصی که entity ناقص می‌سازند."""
    s = _BOLD2.sub(r"*\1*", s)
    # ستاره‌ی تکی بی‌جفت entity را می‌شکند؛ اگر تعداد فرد بود، حذف‌شان کن.
    if s.count("*") % 2:
        s = s.replace("*", "")
    return _SPECIAL.sub(r"\\\1", s)


def _split_row(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def rich_to_legacy(text: str) -> str:
    out: list[str] = []
    header: list[str] | None = None
    in_table = False
    for raw in text.splitlines():
        line = raw.rstrip()
        if line.lstrip().startswith("|"):
            if _TABLE_SEP.match(line.strip()):
                continue
            cells = _split_row(line)
            if not in_table:
                header, in_table = cells, True
                continue
            if header and len(header) == len(cells) and len(cells) >= 2:
                first = _clean_inline(cells[0]).replace("*", "")
                rest = "؛ ".join(_clean_inline(c) for c in cells[1:] if c)
                out.append(f"• *{first}* — {rest}" if rest else f"• *{first}*")
            else:
                out.append("• " + "؛ ".join(_clean_inline(c) for c in cells if c))
            continue
        in_table, header = False, None
        m = _HEADING.match(line)
        if m:
            out.append(f"*{_clean_inline(m.group(1)).replace('*', '')}*")
        elif line.lstrip().startswith(("- ", "* ")):
            out.append("• " + _clean_inline(line.lstrip()[2:]))
        else:
            out.append(_clean_inline(line))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def legacy_to_plain(text: str) -> str:
    """نشانه‌گذاری Markdown قدیمی را تا حد ممکن به متن قابل‌خواندن تبدیل می‌کند."""
    text = re.sub(r"\\([_\x60\[])", r"\1", text)
    text = re.sub(r"\*([^*\n]+)\*", r"\1", text)
    text = text.replace("`", "")
    return text

def rich_to_plain(text: str) -> str:
    """Rich Markdown را به متن ساده با حفظ تبدیل جدول‌ها/فهرست‌ها تبدیل می‌کند."""
    return legacy_to_plain(rich_to_legacy(text))


def split_legacy(text: str, limit: int = LEGACY_LIMIT) -> list[str]:
    """تکه‌تکه‌کردن با رعایت UTF-16، ترجیحاً در مرز واژه‌ها و بدون حذف فاصله‌ها."""
    if utf16_len(text) <= limit:
        return [text]

    parts: list[str] = []
    current = ""
    current_units = 0
    for token in re.findall(r"\\s+|\\S+", text):
        token_units = utf16_len(token)
        if token_units > limit:
            if current:
                parts.append(current)
                current, current_units = "", 0
            chunks = split_into_chunks(token, limit)
            parts.extend(chunks[:-1])
            current = chunks[-1]
            current_units = utf16_len(current)
            continue
        if current_units + token_units > limit:
            parts.append(current)
            current, current_units = token, token_units
        else:
            current += token
            current_units += token_units
    if current:
        parts.append(current)
    return parts
