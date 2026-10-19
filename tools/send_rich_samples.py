# tools/send_rich_samples.py
#
# سه روش راست‌چین‌کردن یک فیلد واقعی دیتابیس را با sendRichMessage به چت اولین
# ادمین می‌فرستد تا روی گوشی مقایسه شود (رندر تلگرام از بیرون قابل‌پیش‌بینی نیست).
#   A) متن بدون تغییر    B) نشانه‌ی RLM (U+200F) اول هر خط    C) لیست شماره‌دار با ارقام فارسی
# توکن از .env (متغیر Token) خوانده می‌شود و هرگز چاپ نمی‌شود.
#
# اجرا:  python tools/send_rich_samples.py DB DEVICE COLUMN
# مثال:  python tools/send_rich_samples.py medical_device.db xray structure

import json
import os
import re
import sqlite3
import sys
import urllib.request

RLM = "‏"
_FA = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def variant_rlm(text: str) -> str:
    out = []
    for ln in text.split("\n"):
        if not ln.strip() or ln.lstrip().startswith("|"):
            out.append(ln)
        elif ln.startswith("## "):
            out.append("## " + RLM + ln[3:])
        elif m := re.match(r"^(\s*(?:[-*]|\d+\.)\s+)(.*)$", ln):
            out.append(m.group(1) + RLM + m.group(2))
        else:
            out.append(RLM + ln)
    return "\n".join(out)


def variant_fa_digits(text: str) -> str:
    return re.sub(r"^(\s*)(\d+)\.", lambda m: m.group(1) + m.group(2).translate(_FA) + ".", text, flags=re.M)


def _load_env():
    path = os.path.join(os.path.dirname(__file__), "..", ".env")
    if os.path.exists(path):
        for ln in open(path, encoding="utf-8"):
            if "=" in ln and not ln.lstrip().startswith("#"):
                k, v = ln.strip().split("=", 1)
                os.environ.setdefault(k, v.strip().strip('"').strip("'"))


def main(argv):
    if len(argv) != 3:
        print(__doc__)
        return 2
    db, device, col = argv
    if col not in ("types", "structure", "operation", "advantages_disadvantages", "safety", "related_technologies"):
        print("ستون نامعتبر")
        return 2
    _load_env()
    token = os.getenv("Token")
    chat = (os.getenv("ADMIN_CHAT_ID") or "").split(",")[0].strip()
    if not token or not chat:
        print("Token یا ADMIN_CHAT_ID در .env نیست")
        return 1
    row = sqlite3.connect(db).execute(f"SELECT {col} FROM information WHERE name=?", (device,)).fetchone()
    if not row or not row[0]:
        print("ردیف یا فیلد خالی")
        return 1
    for label, text in (("A (بدون تغییر)", row[0]), ("B (RLM)", variant_rlm(row[0])), ("C (ارقام فارسی)", variant_fa_digits(row[0]))):
        body = json.dumps({"chat_id": chat, "rich_message": {"markdown": f"## نسخه {label}\n\n{text}"}}).encode()
        req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendRichMessage", body, {"Content-Type": "application/json"})
        try:
            urllib.request.urlopen(req, timeout=30)
            print("ارسال شد:", label)
        except Exception as e:  # توکن در پیام خطا نیست؛ فقط کد وضعیت
            print("شکست:", label, getattr(e, "code", type(e).__name__))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
