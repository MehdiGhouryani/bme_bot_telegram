# tests/test_admin_utils.py
#
# تست‌های notify_admins: باید ارسال به هر ادمین را
# مستقل از بقیه محافظت کند — قبلاً suggestion.py این محافظت را نداشت.

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import pytest_asyncio

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_bot import config  # noqa: E402
from bme_bot.db import admins_repository, app_connection  # noqa: E402
from bme_bot.utils import admin as admin_utils  # noqa: E402
from bme_bot.utils.admin import notify_admins  # noqa: E402
from bme_bot.handlers import suggestion  # noqa: E402


class FakeBot:
    def __init__(self, fail_for=None):
        self.fail_for = fail_for or set()
        self.sent = []

    async def send_message(self, chat_id, text, parse_mode=None):
        if chat_id in self.fail_for:
            raise RuntimeError(f"simulated failure for {chat_id}")
        self.sent.append((chat_id, text))


@pytest.mark.asyncio
async def test_notify_admins_sends_to_all(monkeypatch):
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["111", "222"])
    bot = FakeBot()
    context = SimpleNamespace(bot=bot)

    await notify_admins(context, "پیام تست")

    assert bot.sent == [("111", "پیام تست"), ("222", "پیام تست")]


@pytest.mark.asyncio
async def test_notify_admins_includes_configured_main_admin_outside_static_list(monkeypatch):
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["111"])
    monkeypatch.setattr(config, "MAIN_ADMIN_CHAT_ID", "222")
    bot = FakeBot()
    await notify_admins(SimpleNamespace(bot=bot), "پیام تست")

    assert bot.sent == [("111", "پیام تست"), ("222", "پیام تست")]


@pytest.mark.asyncio
async def test_notify_admins_one_failure_does_not_block_others(monkeypatch):
    """یافته‌ی ۷: اگر ارسال به یک ادمین شکست بخورد، بقیه‌ی ادمین‌ها همچنان
    پیام را دریافت می‌کنند."""
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["111", "222", "333"])
    bot = FakeBot(fail_for={"222"})
    context = SimpleNamespace(bot=bot)

    await notify_admins(context, "پیام تست")

    assert ("111", "پیام تست") in bot.sent
    assert ("333", "پیام تست") in bot.sent
    assert not any(c == "222" for c, _ in bot.sent)


@pytest.mark.asyncio
async def test_notify_admins_empty_list_does_not_raise(monkeypatch):
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", [])
    bot = FakeBot()
    context = SimpleNamespace(bot=bot)

    await notify_admins(context, "پیام تست")  # نباید استثنایی بیندازد
    assert bot.sent == []


@pytest.mark.asyncio
async def test_suggestion_message_still_thanks_user_even_if_an_admin_send_fails(monkeypatch):
    """یافته‌ی ۷ در عمل: قبلاً اگر ارسال به یک ادمین شکست می‌خورد، کاربر هرگز
    پیام «ممنون از پیشنهادتون» را نمی‌دید. حالا باید همیشه ببیند."""
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["111", "222"])
    bot = FakeBot(fail_for={"111"})

    replies = []

    class FakeMessage:
        text = "لطفاً حالت شب اضافه کنید"
        from_user = SimpleNamespace(full_name="Test User", username="testuser", id=42)

        async def reply_text(self, text):
            replies.append(text)

    update = SimpleNamespace(message=FakeMessage())
    context = SimpleNamespace(bot=bot, user_data={"awaiting_request": True})

    await suggestion.handle_suggestion_message(update, context)

    assert replies == ["ممنون از پیشنهادتون! ما اون رو بررسی خواهیم کرد."]
    assert context.user_data["awaiting_request"] is False
    assert ("222", ) == tuple(c for c, _ in bot.sent)  # ادمین ۲۲۲ پیام را دریافت کرد، ۱۱۱ شکست خورد


# --- ادمین‌های دینامیک (پنل «مدیریت ادمین‌ها») ---

@pytest_asyncio.fixture
async def temp_users_db(tmp_path, monkeypatch):
    db_path = tmp_path / "users_test.db"
    monkeypatch.setattr(config, "USERS_DB_PATH", str(db_path))
    monkeypatch.setattr(admin_utils, "_dynamic_admin_ids", set())
    monkeypatch.setattr(admin_utils, "_dynamic_main_admin_ids", set())
    await app_connection.setup_users_database()
    return db_path

@pytest.mark.asyncio
async def test_legacy_admin_rows_migrate_to_regular_without_data_loss(tmp_path, monkeypatch):
    import sqlite3

    db_path = tmp_path / "legacy_users.db"
    monkeypatch.setattr(config, "USERS_DB_PATH", str(db_path))
    monkeypatch.setattr(admin_utils, "_dynamic_admin_ids", set())
    monkeypatch.setattr(admin_utils, "_dynamic_main_admin_ids", set())

    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "CREATE TABLE admins (user_id INTEGER PRIMARY KEY, added_by INTEGER NOT NULL, added_at TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT INTO admins (user_id, added_by, added_at) VALUES (777, 111, '2026-01-02 03:04:05')"
        )
        conn.commit()
    finally:
        conn.close()

    await app_connection.setup_users_database()

    rows = await admins_repository.list_admins()
    assert rows == [{
        "user_id": 777, "added_by": 111, "added_at": "2026-01-02 03:04:05", "role": "regular",
    }]





def test_is_admin_true_for_static_env_list(monkeypatch):
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["111"])
    assert admin_utils.is_admin(111) is True
    assert admin_utils.is_admin(222) is False

def test_configured_main_admin_is_admin_even_when_not_in_static_admin_list(monkeypatch):
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["222"])
    monkeypatch.setattr(config, "MAIN_ADMIN_CHAT_ID", "111")

    assert admin_utils.is_admin(111) is True
    assert admin_utils.is_main_admin(111) is True
    assert admin_utils.get_all_admin_ids() == ["222", "111"]



def test_is_admin_true_for_dynamically_added_admin(monkeypatch):
    """ادمینی که فقط از طریق افزودن دینامیک اضافه شده (نه تو ADMIN_CHAT_ID
    استاتیک)، باید is_admin() رو هم True بگیره — همون تابعی که همه‌ی
    فیچرهای بات (equipment/quiz/ocr/stt/...) باهاش چک می‌کنن."""
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["111"])
    admin_utils._dynamic_admin_ids.add("777")

    assert admin_utils.is_admin(777) is True
    assert admin_utils.is_admin(888) is False


def test_is_main_admin_only_true_for_configured_main_admin(monkeypatch):
    """Static admins stay regular unless they are the configured main admin."""
    monkeypatch.setattr(config, "MAIN_ADMIN_CHAT_ID", "111")
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["111", "222"])
    monkeypatch.setattr(admin_utils, "_dynamic_main_admin_ids", set())
    admin_utils._dynamic_admin_ids.add("777")

    assert admin_utils.is_main_admin(111) is True
    assert admin_utils.is_main_admin(222) is False
    assert admin_utils.is_main_admin(777) is False


def test_is_main_admin_true_for_dynamic_main_admin(monkeypatch):
    monkeypatch.setattr(config, "MAIN_ADMIN_CHAT_ID", "111")
    monkeypatch.setattr(admin_utils, "_dynamic_main_admin_ids", {"777"})

    assert admin_utils.is_main_admin(111) is True
    assert admin_utils.is_main_admin(777) is True
    assert admin_utils.is_main_admin(888) is False


def test_is_main_admin_false_when_not_configured(monkeypatch):
    monkeypatch.setattr(config, "MAIN_ADMIN_CHAT_ID", None)
    assert admin_utils.is_main_admin(111) is False


@pytest.mark.asyncio
async def test_load_dynamic_admins_populates_admin_and_role_caches_from_db(temp_users_db):
    await admins_repository.add_admin(777, added_by=111)
    await admins_repository.add_admin(888, added_by=111, role="main")
    assert admin_utils._dynamic_admin_ids == set()
    assert admin_utils._dynamic_main_admin_ids == set()

    await admin_utils.load_dynamic_admins()

    assert admin_utils._dynamic_admin_ids == {"777", "888"}
    assert admin_utils._dynamic_main_admin_ids == {"888"}
    assert admin_utils.is_main_admin(888) is True


@pytest.mark.asyncio
async def test_add_dynamic_admin_persists_and_updates_cache_immediately(temp_users_db):
    """بدون نیاز به ریستارت بات — هم دیتابیس هم کش همون لحظه به‌روز می‌شن."""
    await admin_utils.add_dynamic_admin(777, added_by=111)

    assert admin_utils.is_admin(777) is True
    stored = await admins_repository.list_admins()
    assert stored == [{
        "user_id": 777, "added_by": 111, "added_at": stored[0]["added_at"], "role": "regular",
    }]


@pytest.mark.asyncio
async def test_add_dynamic_main_admin_persists_role_and_updates_authorization_cache(temp_users_db):
    await admin_utils.add_dynamic_admin(778, added_by=111, role="main")

    assert admin_utils.is_admin(778) is True
    assert admin_utils.is_main_admin(778) is True
    stored = await admins_repository.list_admins()
    assert len(stored) == 1
    assert stored[0]["user_id"] == 778
    assert stored[0]["role"] == "main"


@pytest.mark.asyncio
async def test_remove_dynamic_admin_persists_and_updates_cache_immediately(temp_users_db):
    await admin_utils.add_dynamic_admin(777, added_by=111)

    removed = await admin_utils.remove_dynamic_admin(777)

    assert removed is True
    assert admin_utils.is_admin(777) is False
    assert admin_utils.is_main_admin(777) is False
    assert await admins_repository.list_admins() == []


@pytest.mark.asyncio
async def test_remove_dynamic_admin_returns_false_when_not_an_admin(temp_users_db):
    removed = await admin_utils.remove_dynamic_admin(999)
    assert removed is False

@pytest.mark.asyncio
async def test_update_dynamic_admin_role_persists_and_updates_authorization_cache(
    temp_users_db, monkeypatch,
):
    # A configured Environment main admin remains available while this dynamic
    # main admin is changed back to regular.
    monkeypatch.setattr(config, "MAIN_ADMIN_CHAT_ID", "111")
    await admin_utils.add_dynamic_admin(777, added_by=111)
    assert admin_utils.is_main_admin(777) is False

    updated = await admin_utils.update_dynamic_admin_role(777, "main")

    assert updated is True
    assert admin_utils.is_main_admin(777) is True
    stored = await admins_repository.list_admins()
    assert stored[0]["role"] == "main"

    await admin_utils.update_dynamic_admin_role(777, "regular")
    assert admin_utils.is_main_admin(777) is False


@pytest.mark.asyncio
async def test_last_dynamic_main_admin_cannot_be_demoted_or_removed(temp_users_db, monkeypatch):
    monkeypatch.setattr(config, "MAIN_ADMIN_CHAT_ID", None)
    await admin_utils.add_dynamic_admin(777, added_by=111, role="main")

    from bme_bot.db.admins_repository import LastMainAdminRequired

    with pytest.raises(LastMainAdminRequired):
        await admin_utils.update_dynamic_admin_role(777, "regular")
    with pytest.raises(LastMainAdminRequired):
        await admin_utils.remove_dynamic_admin(777)

    assert admin_utils.is_main_admin(777) is True
    assert (await admins_repository.list_admins())[0]["role"] == "main"


@pytest.mark.asyncio
async def test_last_dynamic_main_admin_can_be_demoted_when_environment_main_exists(
    temp_users_db, monkeypatch,
):
    monkeypatch.setattr(config, "MAIN_ADMIN_CHAT_ID", "111")
    await admin_utils.add_dynamic_admin(777, added_by=111, role="main")

    assert await admin_utils.update_dynamic_admin_role(777, "regular")
    assert admin_utils.is_main_admin(777) is False
    assert admin_utils.is_main_admin(111) is True



@pytest.mark.asyncio
async def test_notify_admins_includes_dynamic_admins_alongside_static_list(monkeypatch):
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["111"])
    admin_utils._dynamic_admin_ids.add("777")
    bot = FakeBot()
    context = SimpleNamespace(bot=bot)

    await notify_admins(context, "پیام تست")

    assert ("111", "پیام تست") in bot.sent
    assert ("777", "پیام تست") in bot.sent
    assert len(bot.sent) == 2


@pytest.mark.asyncio
async def test_notify_admins_does_not_duplicate_when_same_id_in_both_lists(monkeypatch):
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["111"])
    admin_utils._dynamic_admin_ids.add("111")
    bot = FakeBot()
    context = SimpleNamespace(bot=bot)

    await notify_admins(context, "پیام تست")

    assert bot.sent == [("111", "پیام تست")]
