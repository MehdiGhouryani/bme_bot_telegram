"""Outside-in HTTPS and host checks, independent of Telegram and the API."""
import json
import os
import shutil
import smtplib
import ssl
import time
from email.message import EmailMessage
from http.client import HTTPSConnection
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]


def public_checks(url):
    site = urlsplit(url)
    if site.scheme != "https" or not site.hostname or site.username or site.password:
        return {"domain"}
    issues = set()
    for label, path in (("web", "/"), ("api", "/api/v1/health/ready")):
        conn = HTTPSConnection(site.hostname, site.port, timeout=5,
                               context=ssl.create_default_context())
        try:
            conn.connect()
            expiry = ssl.cert_time_to_seconds(conn.sock.getpeercert()["notAfter"])
            if expiry - time.time() < 14 * 86400:
                issues.add("tls_expiry")
            conn.request("GET", path, headers={"Cache-Control": "no-cache"})
            response = conn.getresponse()
            body = response.read(4096)
            if response.status != 200 or not body:
                issues.add(label)
            elif label == "api" and json.loads(body) != {"status": "ready"}:
                issues.add(label)
            elif label == "web" and "text/html" not in response.getheader("Content-Type", ""):
                issues.add(label)
        except Exception:
            issues.add(label)
        finally:
            conn.close()
    return issues


def local_checks(env):
    issues = set()
    now = time.time()
    try:
        if not 0 <= now - (ROOT / ".stack-pulse").stat().st_mtime <= 45:
            issues.add("bot")
    except OSError:
        issues.add("bot")
    folder = Path(env.get("BACKUP_DIR") or ROOT / "backups") / "daily"
    try:
        data = json.loads((folder / "restore.json").read_text())
        if isinstance(data, dict) and data.get("offsite") is False:
            issues.add("offsite")
        if not (data["users"] is True and data["equipment"] is True
                and 0 <= now - data["checked"] < 26 * 3600):
            issues.add("restore")
    except (OSError, ValueError, KeyError, TypeError):
        issues.add("restore")
    for path in (folder, Path(env.get("USERS_DB_PATH") or "users.db").parent,
                 Path(env.get("EQUIPMENT_DB_PATH") or "medical_device.db").parent):
        try:
            usage = shutil.disk_usage(path)
            if usage.free < max(usage.total * .05, 512 * 1024**2):
                issues.add("disk")
        except OSError:
            issues.add("disk")
    return issues


def notify(issues, recipient):
    note = EmailMessage()
    note["To"] = recipient
    note["From"] = "studentsbme@localhost"
    note["Subject"] = "StudentsBME " + ("alert" if issues else "recovered")
    note.set_content(", ".join(sorted(issues)) or "All monitored checks passed.")
    with smtplib.SMTP("127.0.0.1", timeout=5) as relay:
        relay.send_message(note)


def report(issues, state, recipient):
    value = ",".join(sorted(issues)) or "healthy"
    previous = state.read_text() if state.exists() else None
    print(f"monitor={value}", flush=True)
    if previous != value:
        if recipient and (issues or previous):
            notify(issues, recipient)
        tmp = state.with_suffix(".tmp")
        tmp.write_text(value)
        tmp.replace(state)
    return bool(issues)


if __name__ == "__main__":
    env = {**dotenv_values(ROOT / ".env"), **os.environ}
    issues = local_checks(env)
    try:
        issues |= public_checks(env.get("WEB_APP_URL") or "")
    except ValueError:
        issues.add("domain")
    raise SystemExit(int(report(issues, ROOT / ".stack-monitor", env.get("BME_ALERT_EMAIL"))))
