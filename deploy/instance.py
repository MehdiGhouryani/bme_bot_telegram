"""Independent systemd entry points. Lock descriptors survive exec."""
import os
import sys

from stack import NODE, ROOT, check, configure, web_env
from watch import supervise


def command(role):
    if role not in ("web", "api", "bot"):
        raise ValueError("unknown service")
    cfg = configure()
    check(cfg.users_db_path.is_file(), "missing users DB")
    web_port, api_port = int(os.environ["WEB_PORT"]), int(os.environ["WEB_API_PORT"])
    if role == "web":
        check(NODE.is_file() and (ROOT / "web/.next/BUILD_ID").is_file(), "run setup")
        return ["node", str(NODE), "start", "-H", "127.0.0.1", "-p", str(web_port)], web_env()
    args = ["bme_bot.app"] if role == "bot" else [
        "uvicorn", "bme_web.app:app", "--host", "127.0.0.1", "--port", str(api_port),
        "--no-access-log", "--forwarded-allow-ips", "127.0.0.1",
    ]
    return [sys.executable, "-m", *args], os.environ.copy()


if __name__ == "__main__":
    role = sys.argv[1]
    args, env = command(role)
    if role == "web":
        os.chdir(ROOT / "web")
    supervise(role, args, env)
