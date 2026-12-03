import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_bot.utils.operation_lifecycle import cleanup_cancelled_operation  # noqa: E402


@pytest.mark.asyncio
async def test_cancel_before_provider_start_releases_reservation_and_deletes_message():
    release = AsyncMock(return_value=True)
    complete = AsyncMock(return_value=False)
    message = SimpleNamespace(delete=AsyncMock())

    await cleanup_cancelled_operation(
        feature="ocr",
        processing_message=message,
        reservation_id="reservation-1",
        provider_started=False,
        release_reservation=release,
        complete_reservation=complete,
    )

    release.assert_awaited_once_with("reservation-1")
    complete.assert_not_awaited()
    message.delete.assert_awaited_once()


@pytest.mark.asyncio
async def test_cancel_after_provider_start_commits_reservation_and_deletes_message():
    release = AsyncMock(return_value=False)
    complete = AsyncMock(return_value=True)
    message = SimpleNamespace(delete=AsyncMock())

    await cleanup_cancelled_operation(
        feature="stt",
        processing_message=message,
        reservation_id="reservation-2",
        provider_started=True,
        release_reservation=release,
        complete_reservation=complete,
    )

    complete.assert_awaited_once_with("reservation-2")
    release.assert_not_awaited()
    message.delete.assert_awaited_once()


@pytest.mark.asyncio
async def test_cancel_cleanup_is_best_effort_when_quota_and_message_cleanup_fail():
    release = AsyncMock(side_effect=RuntimeError("database unavailable"))
    message = SimpleNamespace(delete=AsyncMock(side_effect=RuntimeError("telegram unavailable")))

    # Cleanup diagnostics must not replace the original CancelledError.
    await cleanup_cancelled_operation(
        feature="quiz",
        processing_message=message,
        reservation_id="reservation-3",
        provider_started=False,
        release_reservation=release,
    )

    release.assert_awaited_once_with("reservation-3")
    message.delete.assert_awaited_once()
