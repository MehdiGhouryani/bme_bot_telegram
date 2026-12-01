import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_bot.utils import error_reporting  # noqa: E402


def test_alert_throttle_cache_is_bounded(monkeypatch):
    monkeypatch.setattr(error_reporting, "_ALERT_CACHE_MAX_ENTRIES", 8)
    error_reporting._last_alert_at.clear()

    for index in range(50):
        assert error_reporting._should_send_alert(f"unique-service-message-{index}")

    assert len(error_reporting._last_alert_at) == 8


def test_alert_throttle_discards_expired_entries():
    error_reporting._last_alert_at.clear()
    error_reporting._last_alert_at["expired"] = (
        error_reporting.time.monotonic() - error_reporting._ALERT_THROTTLE_SECONDS - 1
    )

    assert error_reporting._should_send_alert("new-alert")
    assert "expired" not in error_reporting._last_alert_at
