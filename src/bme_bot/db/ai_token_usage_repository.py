"""Content-free daily aggregates of provider-reported AI token usage."""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from . import app_connection

logger = logging.getLogger(__name__)

_TRUNCATED_REASONS = {
    "length", "max_tokens", "max_output_tokens", "max_tokens_reached",
    "max_output_tokens_reached", "max_tokens_exceeded", "max_output_tokens_exceeded",
}


def _count(usage, field: str) -> int | None:
    if usage is None:
        return None
    value = usage.get(field) if isinstance(usage, dict) else getattr(usage, field, None)
    try:
        parsed = int(value) if value is not None else None
    except (TypeError, ValueError):
        return None
    return parsed if parsed is not None and parsed >= 0 else None


async def record_daily_usage(*, feature: str, model: str, usage, finish_reason=None) -> bool:
    """Upsert one request into daily totals; storage errors never break AI."""
    feature = feature.strip()[:48] if isinstance(feature, str) and feature.strip() else "unknown"
    model = model.strip()[:160] if isinstance(model, str) and model.strip() else "unknown"
    prompt = _count(usage, "prompt_tokens")
    completion = _count(usage, "completion_tokens")
    total = _count(usage, "total_tokens")
    if total is None and prompt is not None and completion is not None:
        total = prompt + completion
    reason = str(finish_reason or "").strip().casefold().replace("-", "_").replace(" ", "_")
    missing = int(prompt is None and completion is None and total is None)
    truncated = int(reason in _TRUNCATED_REASONS)
    now = datetime.now(timezone.utc)
    try:
        async with app_connection.get_connection() as conn:
            await conn.execute(
                """INSERT INTO ai_token_usage_daily
                   (usage_date, feature, model, request_count, prompt_tokens,
                    completion_tokens, total_tokens, usage_missing_count,
                    truncated_count, updated_at)
                   VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(usage_date, feature, model) DO UPDATE SET
                     request_count = ai_token_usage_daily.request_count + 1,
                     prompt_tokens = ai_token_usage_daily.prompt_tokens + excluded.prompt_tokens,
                     completion_tokens = ai_token_usage_daily.completion_tokens + excluded.completion_tokens,
                     total_tokens = ai_token_usage_daily.total_tokens + excluded.total_tokens,
                     usage_missing_count = ai_token_usage_daily.usage_missing_count + excluded.usage_missing_count,
                     truncated_count = ai_token_usage_daily.truncated_count + excluded.truncated_count,
                     updated_at = excluded.updated_at""",
                (now.date().isoformat(), feature, model, prompt or 0, completion or 0,
                 total or 0, missing, truncated, now.strftime("%Y-%m-%d %H:%M:%S")),
            )
            await conn.execute("DELETE FROM ai_token_usage_daily WHERE usage_date < date('now', '-365 days')")
            await conn.commit()
        return True
    except Exception as exc:
        logger.warning(
            "AI usage aggregate write failed feature=%s model=%s error_type=%s",
            feature, model, type(exc).__name__,
        )
        return False


async def get_usage_summary(*, days: int = 30) -> list[dict]:
    """Return daily numeric aggregates without user-level data."""
    days = max(1, min(int(days), 365))
    async with app_connection.get_connection() as conn:
        async with conn.execute(
            """SELECT usage_date, feature, model, request_count, prompt_tokens,
                      completion_tokens, total_tokens, usage_missing_count, truncated_count
               FROM ai_token_usage_daily WHERE usage_date >= date('now', ?)
               ORDER BY usage_date DESC, total_tokens DESC""",
            (f"-{days - 1} days",),
        ) as cursor:
            rows = await cursor.fetchall()
    columns = ("usage_date", "feature", "model", "request_count", "prompt_tokens",
               "completion_tokens", "total_tokens", "usage_missing_count", "truncated_count")
    return [dict(zip(columns, row)) for row in rows]
