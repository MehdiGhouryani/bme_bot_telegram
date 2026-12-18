"""Watch the single systemd child. A failed probe must persist before restart."""
import os
import signal
import subprocess
import time
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

OPENER = build_opener(ProxyHandler({}))


def service_url(role):
    if role == "web":
        return f"http://127.0.0.1:{os.getenv('WEB_PORT', '3000')}/"
    if role == "api":
        return f"http://127.0.0.1:{os.getenv('WEB_API_PORT', '8000')}/api/v1/health/live"
    raise ValueError("unknown service")


def responsive(role, pulse):
    if role == "bot":
        return pulse.is_file() and 0 <= time.time() - pulse.stat().st_mtime <= 30
    with OPENER.open(service_url(role), timeout=3) as response:
        return response.status == 200


def supervise(role, args, env):
    pulse = Path(__file__).resolve().parents[1] / ".stack-pulse"
    if role == "bot":
        pulse.unlink(missing_ok=True)
        env["BME_PULSE_PATH"] = str(pulse)
    stopping = False

    def stop(*_):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    proc = subprocess.Popen(args, env=env, pass_fds=(8, 9))
    try:
        next_check = time.monotonic() + 45
        failures = 0
        while not stopping:
            if proc.poll() is not None:
                raise RuntimeError("service exited")
            if time.monotonic() >= next_check:
                try:
                    ok = responsive(role, pulse)
                except OSError:
                    ok = False
                failures = 0 if ok else failures + 1
                if failures >= 3:
                    raise RuntimeError("service unresponsive")
                next_check = time.monotonic() + 10
            time.sleep(0.5)
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(30)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        if role == "bot":
            pulse.unlink(missing_ok=True)
