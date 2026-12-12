# tests/test_stt_usage_repository.py
#
# تست محدودیت روزانه (بر مبنای ثانیه، نه تعداد) و کول‌داون STT.
#
# سقف بر مبنای ثانیه است، نه تعداد — از feature_limits خوانده می‌شود؛
# فیکسچر این فایل آن جدول را هم می‌سازد (seed: ۳۰۰ ثانیه = ۵ دقیقه). امضای
# check_stt_limit/increment_stt_usage شامل duration_seconds است.

import sqlite3
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_bot import config  # noqa: E402
from bme_bot.db import stt_usage_repository, usage_limit_helper  # noqa: E402

STT_DAILY_LIMIT_SECONDS_SEED = 300  # ۵ دقیقه
STT_COOLDOWN_SEED = 60


@pytest.fixture
def temp_users_db(tmp_path, monkeypatch):
    db_path = tmp_path / "users_test.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """CREATE TABLE stt_usage (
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
        "INSERT INTO feature_limits (feature_name, daily_limit, cooldown_seconds, unit) VALUES (?, ?, ?, 'seconds')",
        ("stt", STT_DAILY_LIMIT_SECONDS_SEED, STT_COOLDOWN_SEED),
    )
    # Production setup creates this shared reservation ledger for every feature.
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
    conn.commit()
    conn.close()

    monkeypatch.setattr(config, "USERS_DB_PATH", str(db_path))
    return db_path


@pytest.mark.asyncio
async def test_first_time_user_is_allowed(temp_users_db):
    can_process, _ = await stt_usage_repository.check_stt_limit(12345, duration_seconds=30)
    assert can_process is True


@pytest.mark.asyncio
async def test_concurrent_first_time_limit_checks_are_read_only(temp_users_db):
    import asyncio
    import aiosqlite

    user_id = 13579
    results = await asyncio.gather(*[
        stt_usage_repository.check_stt_limit(user_id, duration_seconds=30)
        for _ in range(12)
    ])

    assert all(allowed for allowed, _message in results)
    async with aiosqlite.connect(str(temp_users_db)) as conn:
        async with conn.execute(
            "SELECT COUNT(*) FROM stt_usage WHERE user_id = ?", (user_id,)
        ) as cursor:
            row = await cursor.fetchone()
    assert row[0] == 0


@pytest.mark.asyncio
async def test_cooldown_blocks_immediate_second_request(temp_users_db):
    user_id = 999
    can_process, _ = await stt_usage_repository.check_stt_limit(user_id, duration_seconds=30)
    assert can_process is True
    await stt_usage_repository.record_attempt(user_id)

    can_process_again, message = await stt_usage_repository.check_stt_limit(user_id, duration_seconds=30)
    assert can_process_again is False
    assert "ثانیه" in message


@pytest.mark.asyncio
async def test_increment_without_record_attempt_does_not_trigger_cooldown(temp_users_db):
    user_id = 111
    await stt_usage_repository.check_stt_limit(user_id, duration_seconds=30)
    await stt_usage_repository.increment_stt_usage(user_id, duration_seconds=30)

    can_process_again, _ = await stt_usage_repository.check_stt_limit(user_id, duration_seconds=30)
    assert can_process_again is True


@pytest.mark.asyncio
async def test_record_attempt_does_not_increment_daily_seconds(temp_users_db):
    user_id = 222
    await stt_usage_repository.check_stt_limit(user_id, duration_seconds=30)
    await stt_usage_repository.record_attempt(user_id)

    import aiosqlite

    async with aiosqlite.connect(str(temp_users_db)) as conn:
        async with conn.execute(
            "SELECT request_count FROM stt_usage WHERE user_id = ?", (user_id,)
        ) as cursor:
            row = await cursor.fetchone()
    assert row[0] == 0


@pytest.mark.asyncio
async def test_daily_limit_enforced_when_cumulative_seconds_exceed_seed(temp_users_db):
    user_id = 555
    import aiosqlite

    async with aiosqlite.connect(str(temp_users_db)) as conn:
        await conn.execute(
            "INSERT INTO stt_usage (user_id, request_count, last_request_date, last_request_timestamp) "
            "VALUES (?, ?, ?, ?)",
            (user_id, STT_DAILY_LIMIT_SECONDS_SEED, usage_limit_helper.get_usage_date(), 0),
        )
        await conn.commit()

    can_process, message = await stt_usage_repository.check_stt_limit(user_id, duration_seconds=1)
    assert can_process is False
    assert "دقیقه" in message
    # ارتباط بهتر با کاربر: سقف روزانه واقعاً تمام شده، پس گفتنِ «فردا» درسته.
    assert "فردا" in message


@pytest.mark.asyncio
async def test_single_file_longer_than_daily_limit_rejected_for_new_user(temp_users_db):
    """اولین باری که کاربر STT استفاده می‌کنه، اگه خودِ همون یه فایل از سقف
    روزانه بیشتر باشه، باید رد بشه - نه این‌که چون ردیفی وجود نداشت قبول بشه."""
    can_process, message = await stt_usage_repository.check_stt_limit(
        777, duration_seconds=STT_DAILY_LIMIT_SECONDS_SEED + 60,
    )
    assert can_process is False
    assert "دقیقه" in message
    # برخلاف تست بالا: این‌جا خودِ فایل از کل سقف روزانه بیشتره، پس فردا هم
    # همین فایل رد می‌شه — گفتنِ «فردا دوباره در دسترسه» این‌جا گمراه‌کننده‌ست.
    assert "فردا" not in message


@pytest.mark.asyncio
async def test_increment_resets_stale_previous_day_seconds(temp_users_db, monkeypatch):
    import aiosqlite

    user_id = 889
    monkeypatch.setattr(usage_limit_helper, "get_usage_date", lambda: "2026-12-13")
    async with aiosqlite.connect(str(temp_users_db)) as conn:
        await conn.execute(
            "INSERT INTO stt_usage (user_id, request_count, last_request_date) VALUES (?, 250, ?)",
            (user_id, "2026-12-12"),
        )
        await conn.commit()

    await stt_usage_repository.increment_stt_usage(user_id, duration_seconds=45)
    result = await stt_usage_repository.get_usage_for_user(user_id)

    assert result == {"seconds": 45, "last_date": "2026-12-13"}


@pytest.mark.asyncio
async def test_increment_then_check_reflects_cumulative_seconds(temp_users_db):
    user_id = 888
    await stt_usage_repository.check_stt_limit(user_id, duration_seconds=30)
    await stt_usage_repository.increment_stt_usage(user_id, duration_seconds=45)

    import aiosqlite

    async with aiosqlite.connect(str(temp_users_db)) as conn:
        async with conn.execute(
            "SELECT request_count FROM stt_usage WHERE user_id = ?", (user_id,)
        ) as cursor:
            row = await cursor.fetchone()
    assert row[0] == 45


@pytest.mark.asyncio
async def test_two_files_summing_past_limit_rejected_on_second(temp_users_db):
    """سقف بر مبنای *مجموع* ثانیه‌ی امروزه - دو فایل که تک‌تک زیر سقفن ولی
    مجموعشون رد می‌شه، باید تو فایل دوم رد بشه."""
    user_id = 654
    can_process_1, _ = await stt_usage_repository.check_stt_limit(user_id, duration_seconds=200)
    assert can_process_1 is True
    await stt_usage_repository.increment_stt_usage(user_id, duration_seconds=200)

    can_process_2, message = await stt_usage_repository.check_stt_limit(user_id, duration_seconds=200)
    assert can_process_2 is False
    assert "دقیقه" in message


# --- get_usage_for_user / reset_usage_for_user («📊 مصرف امروز» تو پنل ادمین) ---

@pytest.mark.asyncio
async def test_get_usage_for_user_returns_none_when_never_used(temp_users_db):
    assert await stt_usage_repository.get_usage_for_user(42) is None


@pytest.mark.asyncio
async def test_get_usage_for_user_reflects_real_seconds_and_date(temp_users_db):
    await stt_usage_repository.increment_stt_usage(42, duration_seconds=125)

    result = await stt_usage_repository.get_usage_for_user(42)

    assert result["seconds"] == 125
    import datetime
    assert result["last_date"] == usage_limit_helper.get_usage_date()


@pytest.mark.asyncio
async def test_reset_usage_for_user_zeroes_only_that_user(temp_users_db):
    await stt_usage_repository.increment_stt_usage(42, duration_seconds=125)
    await stt_usage_repository.increment_stt_usage(99, duration_seconds=60)

    await stt_usage_repository.reset_usage_for_user(42)

    assert (await stt_usage_repository.get_usage_for_user(42))["seconds"] == 0
    assert (await stt_usage_repository.get_usage_for_user(99))["seconds"] == 60  # دست‌نخورده
