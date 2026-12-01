import logging
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_bot.utils.log_context import (  # noqa: E402
    CorrelationIdFilter,
    get_correlation_id,
    with_update_correlation,
)


@pytest.mark.asyncio
async def test_update_correlation_is_propagated_and_reset():
    observed = []

    @with_update_correlation
    async def handler(update, context):
        observed.append(get_correlation_id())
        return "ok"

    assert get_correlation_id() == "-"
    result = await handler(SimpleNamespace(update_id=123456), None)

    assert result == "ok"
    assert observed == ["tg-123456"]
    assert get_correlation_id() == "-"


def test_log_filter_adds_default_correlation_id():
    record = logging.LogRecord("test", logging.INFO, __file__, 1, "message", (), None)

    assert CorrelationIdFilter().filter(record)
    assert record.correlation_id == "-"
