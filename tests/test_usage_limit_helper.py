# tests/test_usage_limit_helper.py
#
# تست منطق مشترک شمارشی (بین ai/ocr/quiz/jozve) — و اینکه allow-list
# جدول جلوی table_name غیرمجاز رو می‌گیره (محافظت دفاعی، دلیلش در خودِ
# usage_limit_helper.py مستند شده).

import sqlite3
import sys
from pathlib import Path

import pytest
import pytest_asyncio

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_bot import config  # noqa: E402
from bme_bot.db import app_connection, stt_usage_repository, usage_limit_helper  # noqa: E402


@pytest.fixture
def temp_users_db(tmp_path, monkeypatch):
    db_path = tmp_path / "users_test.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """CREATE TABLE quiz_usage (
            user_id INTEGER PRIMARY KEY,
            request_count INTEGER DEFAULT 0,
            last_request_date TEXT,
            last_request_timestamp INTEGER DEFAULT 0
        )"""
    )
    conn.execute(
        """CREATE TABLE feature_limits (
            feature_name TEXT PRIMARY KEY,
            daily_limit INTEGER NOT NULL,
            cooldown_seconds INTEGER NOT NULL,
            unit TEXT NOT NULL DEFAULT 'count'
        )"""
    )
    conn.execute(
        "INSERT INTO feature_limits (feature_name, daily_limit, cooldown_seconds, unit) VALUES ('quiz', 3, 60, 'count')"
    )
    conn.execute(
        """CREATE TABLE usage_reservations (
            reservation_id TEXT PRIMARY KEY,
            feature_name TEXT NOT NULL,
            table_name TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            usage_date TEXT NOT NULL,
            amount INTEGER NOT NULL CHECK (amount > 0),
            reserved_at INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'reserved'
                CHECK (status IN ('reserved', 'committed', 'released', 'expired'))
        )"""
    )
    conn.execute(
        "CREATE INDEX idx_usage_reservations_lookup "
        "ON usage_reservations(feature_name, user_id, usage_date, status)"
    )
    conn.commit()
    conn.close()
    monkeypatch.setattr(config, "USERS_DB_PATH", str(db_path))
    return db_path


@pytest.mark.asyncio
async def test_check_limit_uses_feature_limits_value(temp_users_db):
    can_process, _ = await usage_limit_helper.check_limit("quiz_usage", "quiz", 111)
    assert can_process is True


@pytest.mark.asyncio
async def test_concurrent_first_time_count_limit_checks_are_read_only(temp_users_db):
    import asyncio
    import aiosqlite

    user_id = 24680
    results = await asyncio.gather(*[
        usage_limit_helper.check_limit("quiz_usage", "quiz", user_id)
        for _ in range(12)
    ])

    assert all(allowed for allowed, _message in results)
    async with aiosqlite.connect(str(temp_users_db)) as conn:
        async with conn.execute(
            "SELECT COUNT(*) FROM quiz_usage WHERE user_id = ?", (user_id,)
        ) as cursor:
            row = await cursor.fetchone()
    assert row[0] == 0


@pytest.mark.asyncio
async def test_daily_limit_enforced_via_shared_helper(temp_users_db):
    user_id = 222
    import aiosqlite

    async with aiosqlite.connect(str(temp_users_db)) as conn:
        await conn.execute(
            "INSERT INTO quiz_usage (user_id, request_count, last_request_date, last_request_timestamp) "
            "VALUES (?, 3, ?, 0)",
            (user_id, usage_limit_helper.get_usage_date()),
        )
        await conn.commit()

    can_process, message = await usage_limit_helper.check_limit("quiz_usage", "quiz", user_id)
    assert can_process is False
    assert "3" in message
    # ارتباط بهتر با کاربر: باید بگه کِی دوباره در دسترسه، نه فقط اینکه رد شده.
    assert "فردا" in message


def test_disallowed_table_name_raises_value_error():
    with pytest.raises(ValueError):
        usage_limit_helper._validate_table("users; DROP TABLE users;--")


def test_disallowed_table_name_is_rejected_even_if_plausible():
    """جدول واقعی ولی خارج از دامنه‌ی این هلپر (مثلاً stt_usage که منطق
    جداگانه‌ی خودش رو داره) هم نباید قبول بشه."""
    with pytest.raises(ValueError):
        usage_limit_helper._validate_table("stt_usage")


@pytest.mark.asyncio
async def test_check_limit_rejects_disallowed_table(temp_users_db):
    with pytest.raises(ValueError):
        await usage_limit_helper.check_limit("not_a_real_table", "quiz", 1)


@pytest.mark.asyncio
async def test_record_attempt_and_increment_rejects_disallowed_table(temp_users_db):
    with pytest.raises(ValueError):
        await usage_limit_helper.record_attempt("not_a_real_table", 1)
    with pytest.raises(ValueError):
        await usage_limit_helper.increment_usage("not_a_real_table", 1)


@pytest.mark.asyncio
async def test_increment_usage_resets_stale_previous_day_count(temp_users_db, monkeypatch):
    import aiosqlite

    user_id = 24682
    monkeypatch.setattr(usage_limit_helper, "get_usage_date", lambda: "2026-12-13")
    async with aiosqlite.connect(str(temp_users_db)) as conn:
        await conn.execute(
            "INSERT INTO quiz_usage (user_id, request_count, last_request_date) VALUES (?, 3, ?)",
            (user_id, "2026-12-12"),
        )
        await conn.commit()

    await usage_limit_helper.increment_usage("quiz_usage", user_id)
    result = await usage_limit_helper.get_usage_for_user("quiz_usage", user_id)

    assert result == {"count": 1, "last_date": "2026-12-13"}


@pytest.mark.asyncio
async def test_increment_usage_via_shared_helper(temp_users_db):
    user_id = 333
    await usage_limit_helper.check_limit("quiz_usage", "quiz", user_id)
    await usage_limit_helper.increment_usage("quiz_usage", user_id)

    import aiosqlite

    async with aiosqlite.connect(str(temp_users_db)) as conn:
        async with conn.execute(
            "SELECT request_count FROM quiz_usage WHERE user_id = ?", (user_id,)
        ) as cursor:
            row = await cursor.fetchone()
    assert row[0] == 1


# --- get_usage_for_user / reset_all_usage_for_user («📊 مصرف امروز» تو پنل ادمین) ---
# فیکسچر بالا فقط quiz_usage می‌سازه؛ اینا هر ۴ جدول لازم دارن (چون
# reset_all_usage_for_user رو همه‌شون تکرار می‌کنه)، پس از راه‌انداز واقعی
# production استفاده می‌کنیم.

@pytest_asyncio.fixture
async def full_users_db(tmp_path, monkeypatch):
    db_path = tmp_path / "full_users_test.db"
    monkeypatch.setattr(config, "USERS_DB_PATH", str(db_path))
    await app_connection.setup_users_database()
    return db_path


@pytest.mark.asyncio
async def test_reservation_maintenance_queries_use_age_index(full_users_db):
    import aiosqlite

    async with aiosqlite.connect(str(full_users_db)) as conn:
        async with conn.execute("PRAGMA index_list(usage_reservations)") as cursor:
            indexes = {row[1] for row in await cursor.fetchall()}

        assert "idx_usage_reservations_reserved_at" in indexes

        async with conn.execute(
            """EXPLAIN QUERY PLAN
               SELECT reservation_id, table_name, user_id, usage_date, amount
               FROM usage_reservations
               WHERE status = 'reserved' AND reserved_at <= ?""",
            (1,),
        ) as cursor:
            plan = " ".join(str(row[3]) for row in await cursor.fetchall())

    assert "idx_usage_reservations_reserved_at" in plan


@pytest.mark.asyncio
async def test_get_usage_for_user_returns_none_when_never_used(full_users_db):
    assert await usage_limit_helper.get_usage_for_user("ai_usage", 42) is None


@pytest.mark.asyncio
async def test_get_usage_for_user_reflects_real_count_and_date(full_users_db):
    await usage_limit_helper.increment_usage("ai_usage", 42)
    await usage_limit_helper.increment_usage("ai_usage", 42)

    result = await usage_limit_helper.get_usage_for_user("ai_usage", 42)

    assert result["count"] == 2
    import datetime
    assert result["last_date"] == usage_limit_helper.get_usage_date()


@pytest.mark.asyncio
async def test_get_usage_for_user_rejects_disallowed_table(full_users_db):
    with pytest.raises(ValueError):
        await usage_limit_helper.get_usage_for_user("not_a_real_table", 42)


@pytest.mark.asyncio
async def test_reset_all_usage_for_user_zeroes_every_feature_for_that_user_only(full_users_db):
    await usage_limit_helper.increment_usage("ai_usage", 42)
    await usage_limit_helper.increment_usage("ocr_usage", 42)
    await usage_limit_helper.increment_usage("quiz_usage", 42)
    await usage_limit_helper.increment_usage("jozve_usage", 42)
    # کاربر دیگه نباید تحت‌تاثیر قرار بگیره
    await usage_limit_helper.increment_usage("ai_usage", 99)

    await usage_limit_helper.reset_all_usage_for_user(42)

    for table in ("ai_usage", "ocr_usage", "quiz_usage", "jozve_usage"):
        result = await usage_limit_helper.get_usage_for_user(table, 42)
        assert result["count"] == 0, f"{table} برای کاربر ۴۲ صفر نشد"

    other_user_result = await usage_limit_helper.get_usage_for_user("ai_usage", 99)
    assert other_user_result["count"] == 1  # کاربر دیگه دست‌نخورده موند

@pytest.mark.asyncio
async def test_reservations_enforce_daily_limit_atomically_under_concurrency(temp_users_db):
    import asyncio
    import aiosqlite

    async with aiosqlite.connect(str(temp_users_db)) as conn:
        await conn.execute(
            "UPDATE feature_limits SET daily_limit = 3, cooldown_seconds = 0 WHERE feature_name = 'quiz'"
        )
        await conn.commit()

    results = await asyncio.gather(*[
        usage_limit_helper.reserve_usage("quiz_usage", "quiz", 4242)
        for _ in range(12)
    ])
    accepted = [reservation for reservation in results if reservation[0]]
    rejected = [reservation for reservation in results if not reservation[0]]

    assert len(accepted) == 3
    assert len(rejected) == 9
    reservation_ids = [reservation[2] for reservation in accepted]
    assert all(reservation_ids)

    assert await usage_limit_helper.complete_usage_reservation(reservation_ids[0]) is True
    # Retrying a completion must not double-count the same reservation.
    assert await usage_limit_helper.complete_usage_reservation(reservation_ids[0]) is False
    for reservation_id in reservation_ids[1:]:
        assert await usage_limit_helper.release_usage_reservation(reservation_id) is True

    async with aiosqlite.connect(str(temp_users_db)) as conn:
        async with conn.execute(
            "SELECT request_count FROM quiz_usage WHERE user_id = 4242"
        ) as cursor:
            row = await cursor.fetchone()
    assert row[0] == 1


@pytest.mark.asyncio
async def test_released_reservation_returns_daily_capacity(temp_users_db):
    import aiosqlite

    async with aiosqlite.connect(str(temp_users_db)) as conn:
        await conn.execute(
            "UPDATE feature_limits SET daily_limit = 1, cooldown_seconds = 0 WHERE feature_name = 'quiz'"
        )
        await conn.commit()

    first = await usage_limit_helper.reserve_usage("quiz_usage", "quiz", 5151)
    assert first[0] is True
    assert await usage_limit_helper.release_usage_reservation(first[2]) is True

    second = await usage_limit_helper.reserve_usage("quiz_usage", "quiz", 5151)
    assert second[0] is True
    assert await usage_limit_helper.complete_usage_reservation(second[2]) is True


@pytest.mark.asyncio
async def test_stt_reservation_counts_audio_seconds_not_file_count(temp_users_db):
    import aiosqlite

    async with aiosqlite.connect(str(temp_users_db)) as conn:
        await conn.execute(
            """CREATE TABLE stt_usage (
                user_id INTEGER PRIMARY KEY,
                request_count INTEGER DEFAULT 0,
                last_request_date TEXT,
                last_request_timestamp INTEGER DEFAULT 0
            )"""
        )
        await conn.execute(
            "INSERT INTO feature_limits (feature_name, daily_limit, cooldown_seconds, unit) "
            "VALUES ('stt', 90, 0, 'seconds')"
        )
        await conn.commit()

    accepted = await usage_limit_helper.reserve_usage(
        "stt_usage", "stt", 6161, amount=60,
    )
    rejected = await usage_limit_helper.reserve_usage(
        "stt_usage", "stt", 6161, amount=31,
    )
    assert accepted[0] is True
    assert rejected[0] is False

    await usage_limit_helper.complete_usage_reservation(accepted[2])
    async with aiosqlite.connect(str(temp_users_db)) as conn:
        async with conn.execute(
            "SELECT request_count FROM stt_usage WHERE user_id = 6161"
        ) as cursor:
            row = await cursor.fetchone()
    assert row[0] == 60

@pytest.mark.asyncio
async def test_stt_reservations_enforce_audio_seconds_atomically_under_concurrency(full_users_db):
    import asyncio
    import aiosqlite

    user_id = 9191
    async with aiosqlite.connect(str(full_users_db)) as conn:
        await conn.execute(
            "UPDATE feature_limits SET daily_limit = 90, cooldown_seconds = 0 WHERE feature_name = 'stt'"
        )
        await conn.commit()

    results = await asyncio.gather(*[
        stt_usage_repository.reserve_stt_usage(user_id, 20)
        for _ in range(12)
    ])
    accepted = [result for result in results if result[0]]
    rejected = [result for result in results if not result[0]]

    assert len(accepted) == 4, f"unexpected reservation results: {results!r}"
    assert len(rejected) == 8
    assert all(result[2] for result in accepted)

    settled = await asyncio.gather(*[
        stt_usage_repository.complete_stt_reservation(result[2])
        for result in accepted
    ])
    assert all(settled)

    async with aiosqlite.connect(str(full_users_db)) as conn:
        async with conn.execute(
            "SELECT request_count FROM stt_usage WHERE user_id = ?", (user_id,)
        ) as cursor:
            row = await cursor.fetchone()
    assert row[0] == 80


@pytest.mark.asyncio
async def test_stale_reservation_is_charged_instead_of_releasing_daily_capacity(temp_users_db, monkeypatch):
    import aiosqlite

    async with aiosqlite.connect(str(temp_users_db)) as conn:
        await conn.execute(
            "UPDATE feature_limits SET daily_limit = 1, cooldown_seconds = 0 WHERE feature_name = 'quiz'"
        )
        await conn.commit()

    clock = {"now": 1_000_000}
    monkeypatch.setattr(usage_limit_helper.time, "time", lambda: clock["now"])
    first = await usage_limit_helper.reserve_usage("quiz_usage", "quiz", 7171)
    assert first[0] is True

    # Simulate a worker crash and a retry after the one-hour reservation TTL.
    clock["now"] += usage_limit_helper._RESERVATION_TTL_SECONDS + 1
    second = await usage_limit_helper.reserve_usage("quiz_usage", "quiz", 7171)

    assert second[0] is False
    assert await usage_limit_helper.release_usage_reservation(first[2]) is False
    async with aiosqlite.connect(str(temp_users_db)) as conn:
        async with conn.execute(
            "SELECT request_count FROM quiz_usage WHERE user_id = 7171"
        ) as cursor:
            row = await cursor.fetchone()
    assert row[0] == 1

def test_usage_date_uses_tehran_timezone_not_server_local_date(monkeypatch):
    from datetime import datetime, timezone

    class FrozenDateTime:
        @staticmethod
        def now(tz):
            return datetime(2026, 1, 1, 22, 0, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(usage_limit_helper, "datetime", FrozenDateTime)

    assert usage_limit_helper.get_usage_date() == "2026-01-02"

@pytest.mark.asyncio
async def test_admin_reset_releases_pending_reservations_for_count_based_features(full_users_db):
    import aiosqlite

    async with aiosqlite.connect(str(full_users_db)) as conn:
        await conn.execute(
            "UPDATE feature_limits SET cooldown_seconds = 0 WHERE feature_name = 'ai'"
        )
        await conn.commit()

    first = await usage_limit_helper.reserve_usage("ai_usage", "ai", 8181)
    assert first[0] is True

    await usage_limit_helper.reset_all_usage_for_user(8181)

    # A late completion from a job started before the admin reset is ignored.
    assert await usage_limit_helper.complete_usage_reservation(first[2]) is False
    second = await usage_limit_helper.reserve_usage("ai_usage", "ai", 8181)
    assert second[0] is True


@pytest.mark.asyncio
async def test_admin_stt_reset_releases_pending_audio_reservation(full_users_db):
    import aiosqlite

    async with aiosqlite.connect(str(full_users_db)) as conn:
        await conn.execute(
            "UPDATE feature_limits SET cooldown_seconds = 0 WHERE feature_name = 'stt'"
        )
        await conn.commit()

    first = await stt_usage_repository.reserve_stt_usage(8282, 45)
    assert first[0] is True

    await stt_usage_repository.reset_usage_for_user(8282)

    assert await stt_usage_repository.complete_stt_reservation(first[2]) is False
    second = await stt_usage_repository.reserve_stt_usage(8282, 45)
    assert second[0] is True
