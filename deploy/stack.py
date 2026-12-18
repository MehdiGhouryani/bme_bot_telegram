"""Run from the checkout root through deploy/run.sh."""
import asyncio
import fcntl
import os
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
NODE = ROOT / "web/node_modules/next/dist/bin/next"


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def service_ports():
    def read_port(name, default):
        raw = os.getenv(name, str(default)).strip()
        try:
            value = int(raw)
        except ValueError:
            raise RuntimeError(f"{name} must be an integer port") from None
        check(1 <= value <= 65535, f"{name} must be between 1 and 65535")
        return value

    web_port = read_port("WEB_PORT", 3000)
    api_port = read_port("WEB_API_PORT", 8000)
    check(web_port != api_port, "WEB_PORT and WEB_API_PORT must differ")
    return web_port, api_port


def configure():
    load_dotenv(ROOT / ".env")
    from bme_web.settings import WebSettings

    cfg = WebSettings.from_env(project_root=ROOT, environ=os.environ)
    web_port, api_port = service_ports()
    os.environ["WEB_PORT"] = str(web_port)
    os.environ["WEB_API_PORT"] = str(api_port)
    check(cfg.telegram_bot_token and cfg.telegram_bot_username, "set Token and WEB_TELEGRAM_BOT_USERNAME")
    check(not os.getenv("SHOP_TESTERS"), "use a separate test environment for SHOP_TESTERS")
    check(cfg.cookie_secure, "WEB_COOKIE_SECURE must be true behind HTTPS")
    check(cfg.data_dir == ROOT / "data", "conflicting WEB_DATA_DIR or DATA_DIR")
    for key, path in (("USERS_DB_PATH", cfg.users_db_path),
                      ("EQUIPMENT_DB_PATH", cfg.equipment_db_path)):
        raw = os.getenv(key)
        check(raw != "" and (not raw or Path(raw).is_absolute()), f"use absolute {key}")
        check(not raw or Path(raw).resolve() == path, f"conflicting WEB_{key}")
        check(raw or not os.getenv("WEB_" + key) or path == ROOT / (
            "users.db" if key == "USERS_DB_PATH" else "medical_device.db"
        ), f"set matching {key}")
        os.environ[key] = str(path)
    users, equipment = cfg.users_db_path, cfg.equipment_db_path
    check(equipment.is_file(), "missing equipment database")
    check(users != equipment and not (users.exists() and users.samefile(equipment)), "database collision")
    with closing(sqlite3.connect(equipment.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("SELECT name FROM information LIMIT 1")
    backup = Path(os.getenv("EQUIPMENT_BACKUP_DIR") or os.getenv("WEB_EQUIPMENT_BACKUP_DIR")
                  or Path(os.getenv("BACKUP_DIR", ROOT / "backups")) / "equipment").resolve()
    for key in ("EQUIPMENT_BACKUP_DIR", "WEB_EQUIPMENT_BACKUP_DIR"):
        check(not os.getenv(key) or Path(os.environ[key]).resolve() == backup, "backup path mismatch")
        os.environ[key] = str(backup)
    os.environ["BME_STACK"] = "1"
    os.environ["WEB_DOCS_ENABLED"] = "false"
    os.environ["WEB_TELEGRAM_BOT_USERNAME"] = cfg.telegram_bot_username
    os.environ["AI_PRIMARY_MODEL"] = cfg.ai_primary_model
    return cfg


async def bootstrap(cfg):
    from bme_bot.db.app_connection import setup_users_database
    from bme_bot.db.maintenance_repository import setup_tables
    from bme_web.migrate import run_migrations

    await setup_users_database()
    await setup_tables()
    await run_migrations(cfg)


def prepare(cfg, fresh):
    from studentsbme.infrastructure.migration_backup import snapshot
    from bme_web.registry_cli import maintain

    users = cfg.users_db_path
    check(not users.exists() if fresh else users.is_file(), "check users DB and setup mode")
    if fresh:
        check(cfg.equipment_db_path != ROOT / "medical_device.db", "fresh requires separate equipment DB")
    if not fresh:
        with closing(sqlite3.connect(users.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("SELECT user_id FROM users LIMIT 1")
    for path in (users, cfg.equipment_db_path):
        backup = snapshot(path, ".pre-stack-")
        if backup:
            print(f"backup={backup}", flush=True)
    asyncio.run(bootstrap(cfg))
    maintain(cfg, "migrate")
    print("schema=prepared")


async def verify():
    from bme_web.app import app

    async with app.router.lifespan_context(app):
        for name in ("auth_enabled", "mini_app_ready", "ai_enabled"):
            check(getattr(app.state, name), f"{name}=false run setup offline")


def supervise():
    children = []
    opener = build_opener(ProxyHandler({}))

    def healthy():
        for label, child in children:
            check(child.poll() is None, f"{label} exited code={child.returncode}")

    def launch(label, cmd, port=None, path="/", **kwargs):
        children.append((label, subprocess.Popen(cmd, **kwargs)))
        deadline = time.monotonic() + 60
        while port:
            healthy()
            try:
                with opener.open(f"http://127.0.0.1:{port}{path}", timeout=2) as response:
                    if response.status == 200:
                        break
            except OSError:
                pass
            check(time.monotonic() < deadline, f"{label} readiness timeout")
            time.sleep(0.5)
        print(f"service={label} state={'ready' if port else 'started'}", flush=True)

    def stop(*_):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        web_port, api_port = service_ports()
        launch("api", [sys.executable, "-m", "uvicorn", "bme_web.app:app",
                       "--host", "127.0.0.1", "--port", str(api_port), "--no-access-log",
                       "--forwarded-allow-ips", "127.0.0.1"],
               api_port, "/api/v1/health/ready")
        launch("web", ["node", str(NODE), "start", "-H", "127.0.0.1", "-p", str(web_port)],
               web_port, cwd=ROOT / "web", env=web_env())
        launch("bot", [sys.executable, "-m", "bme_bot.app"])
        while True:
            healthy()
            time.sleep(1)
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        for _, proc in reversed(children):
            if proc.poll() is None:
                proc.terminate()
        deadline = time.monotonic() + 35
        for _, proc in children:
            try:
                proc.wait(timeout=max(0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def web_env():
    web_port, api_port = service_ports()
    return {"PATH": os.environ["PATH"], "HOME": str(Path.home()),
            "WEB_PORT": str(web_port), "WEB_API_PORT": str(api_port),
            "API_ORIGIN": f"http://127.0.0.1:{api_port}", "NEXT_TELEMETRY_DISABLED": "1"}


def main(mode):
    os.umask(0o077)
    cfg = configure()
    with os.fdopen(9, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for port in service_ports():
            with socket.socket() as sock:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind(("127.0.0.1", port))
        if mode in ("setup", "fresh"):
            check(not cfg.users_db_path.exists() if mode == "fresh" else cfg.users_db_path.is_file(),
                  "setup requires existing users DB; fresh requires unused path")
            check(shutil.which("npm"), "npm required")
            for args in (["npm", "ci"], ["npm", "run", "build"]):
                subprocess.run(args, cwd=ROOT / "web", env=web_env(), check=True)
            prepare(cfg, mode == "fresh")
        check(cfg.users_db_path.is_file(), "missing users DB")
        asyncio.run(verify())
        if mode == "start":
            check(NODE.is_file() and (ROOT / "web/.next/BUILD_ID").is_file(), "run setup")
            supervise()
        print("stack=checked")


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except Exception as exc:
        reason = str(exc) if type(exc) is RuntimeError else type(exc).__name__
        sys.exit(f"stack=blocked reason={reason}")
