# tests/test_maintenance_callbacks.py
#
# فاز M2. آبجکت‌های جعلی سبک‌وزن، هم‌الگو با
# test_equipment_callbacks.py.

import asyncio
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest, NetworkError

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_bot import config, equipment_tree  # noqa: E402
from bme_bot.db import maintenance_repository as mr  # noqa: E402
from bme_bot.handlers import maintenance_callbacks as mc  # noqa: E402
from bme_bot.utils.operation_manager import ManagedOperationManager, OPERATION_MANAGER_KEY  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_tree_cache():
    equipment_tree._TREE = None
    yield
    equipment_tree._TREE = None


@pytest.fixture
def temp_equipment_db(tmp_path, monkeypatch):
    db_path = tmp_path / "medical_device_test.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """CREATE TABLE device_maintenance_status (
            device_name TEXT PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 0
        )"""
    )
    conn.execute(
        """CREATE TABLE device_maintenance_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT, device_name TEXT NOT NULL, item_key TEXT NOT NULL,
            content_type TEXT NOT NULL, text_content TEXT, file_id TEXT,
            display_order INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL DEFAULT (datetime('now'))
        )"""
    )
    conn.commit()
    conn.close()
    monkeypatch.setattr(config, "EQUIPMENT_DB_PATH", str(db_path))
    return db_path


@pytest.fixture(autouse=True)
def _admin(monkeypatch):
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["42"])


class FakeQuery:
    def __init__(self, data, chat_id=111):
        self.data = data
        self.answers = []
        self.edited_text = None
        self.edited_reply_markup = None
        self.message = SimpleNamespace(chat_id=chat_id)

    async def answer(self, text=None, show_alert=False):
        self.answers.append((text, show_alert))

    async def edit_message_text(self, text, reply_markup=None):
        self.edited_text = text
        self.edited_reply_markup = reply_markup


class FakeBot:
    def __init__(self):
        self.sent_messages = []
        self.sent_photos = []
        self.sent_videos = []

    async def send_message(self, chat_id, text, reply_markup=None):
        self.sent_messages.append((chat_id, text, reply_markup))

    async def send_photo(self, chat_id, photo, caption=None):
        self.sent_photos.append((chat_id, photo, caption))

    async def send_video(self, chat_id, video, caption=None):
        self.sent_videos.append((chat_id, video, caption))


def _callback_update(query, user_id=1, bot=None):
    return SimpleNamespace(callback_query=query, effective_user=SimpleNamespace(id=user_id), bot=bot or FakeBot())


def _context(bot=None):
    return SimpleNamespace(bot=bot or FakeBot())


def _flatten(markup):
    return [btn.callback_data for row in markup.inline_keyboard for btn in row]


_BASE_MARKUP = InlineKeyboardMarkup([[InlineKeyboardButton("انواع دستگاه", callback_data="xray:types:imaging_devices")]])


# --- with_maintenance_button ---

@pytest.mark.asyncio
async def test_admin_always_gets_manage_button_even_if_disabled(temp_equipment_db):
    result = await mc.with_maintenance_button(_BASE_MARKUP, "xray", user_id=42)
    callback_datas = _flatten(result)
    assert "maint_admin_open:xray" in callback_datas


@pytest.mark.asyncio
async def test_admin_gets_view_and_manage_buttons_when_enabled_and_populated(temp_equipment_db):
    await mr.set_enabled("xray", True)
    await mr.add_item("xray", "spare_parts", "text", "x", None)

    result = await mc.with_maintenance_button(_BASE_MARKUP, "xray", user_id=42)

    callback_datas = _flatten(result)
    assert callback_datas[-2:] == ["maint_view_open:xray", "maint_admin_open:xray"]


@pytest.mark.asyncio
async def test_admin_gets_only_manage_button_when_enabled_but_empty(temp_equipment_db):
    await mr.set_enabled("xray", True)

    result = await mc.with_maintenance_button(_BASE_MARKUP, "xray", user_id=42)

    callback_datas = _flatten(result)
    assert callback_datas[-1] == "maint_admin_open:xray"
    assert "maint_view_open:xray" not in callback_datas


@pytest.mark.asyncio
async def test_admin_manage_button_survives_maintenance_status_lookup_failure(
    temp_equipment_db, monkeypatch,
):
    async def fail_lookup(_device):
        raise RuntimeError("database temporarily unavailable")

    monkeypatch.setattr(mc.maintenance_repository, "is_enabled", fail_lookup)

    result = await mc.with_maintenance_button(_BASE_MARKUP, "xray", user_id=42)

    callback_datas = _flatten(result)
    assert callback_datas[-1] == "maint_admin_open:xray"
    assert "maint_view_open:xray" not in callback_datas


@pytest.mark.asyncio
async def test_regular_user_gets_no_button_when_disabled(temp_equipment_db):
    await mr.add_item("xray", "spare_parts", "text", "x", None)  # محتوا هست ولی enabled نیست
    result = await mc.with_maintenance_button(_BASE_MARKUP, "xray", user_id=1)
    assert result is _BASE_MARKUP  # هیچ ردیفی اضافه نشد


@pytest.mark.asyncio
async def test_regular_user_gets_no_button_when_enabled_but_empty(temp_equipment_db):
    await mr.set_enabled("xray", True)
    result = await mc.with_maintenance_button(_BASE_MARKUP, "xray", user_id=1)
    assert result is _BASE_MARKUP


@pytest.mark.asyncio
async def test_regular_user_gets_view_button_when_enabled_and_populated(temp_equipment_db):
    await mr.set_enabled("xray", True)
    await mr.add_item("xray", "spare_parts", "text", "x", None)

    result = await mc.with_maintenance_button(_BASE_MARKUP, "xray", user_id=1)

    callback_datas = _flatten(result)
    assert "maint_view_open:xray" in callback_datas
    assert "maint_admin_open:xray" not in callback_datas


@pytest.mark.asyncio
async def test_with_maintenance_button_preserves_existing_rows(temp_equipment_db):
    result = await mc.with_maintenance_button(_BASE_MARKUP, "xray", user_id=42)
    callback_datas = _flatten(result)
    assert "xray:types:imaging_devices" in callback_datas  # ردیف اصلی دست‌نخورده


# --- route: maint_view_open ---

@pytest.mark.asyncio
async def test_view_open_rejects_fabricated_device(temp_equipment_db):
    query = FakeQuery("maint_view_open:not_real")
    await mc.route(_callback_update(query), _context(), query.data)
    assert query.answers[0][1] is True


@pytest.mark.asyncio
async def test_view_open_alerts_when_nothing_populated(temp_equipment_db):
    await mr.set_enabled("xray", True)  # فعال ولی خالی (نباید عملاً پیش بیاید، محافظ دفاعی)
    query = FakeQuery("maint_view_open:xray")
    await mc.route(_callback_update(query), _context(), query.data)
    assert query.answers[0][1] is True


@pytest.mark.asyncio
async def test_view_open_lists_only_populated_sub_items_in_catalog_order(temp_equipment_db):
    await mr.set_enabled("xray", True)
    await mr.add_item("xray", "calibration", "text", "a", None)
    await mr.add_item("xray", "common_failures", "text", "b", None)
    query = FakeQuery("maint_view_open:xray")

    await mc.route(_callback_update(query), _context(), query.data)

    callback_datas = _flatten(query.edited_reply_markup)
    assert callback_datas[:2] == ["maint_view_v:xray:common_failures", "maint_view_v:xray:calibration"]
    assert callback_datas[-1] == "xray"  # دکمه‌ی بازگشت، عیناً callback دستگاه


@pytest.mark.asyncio
async def test_custom_section_view_callback_stays_within_telegram_limit_for_long_device(temp_equipment_db):
    device = "surgical_instruments"
    section_key = await mr.create_section(
        device, "تعمیرات تخصصی",
        operation_id="public-long-device-custom-section", admin_id=42,
    )
    await mr.set_enabled(device, True)
    await mr.add_item(device, section_key, "text", "محتوای قابل مشاهده", None)
    query = FakeQuery(f"maint_view_open:{device}")

    await mc.route(_callback_update(query), _context(), query.data)

    callbacks = _flatten(query.edited_reply_markup)
    expected = f"maint_view_v:{device}:{section_key}"
    assert expected in callbacks
    assert all(1 <= len(value.encode("utf-8")) <= 64 for value in callbacks)

    detail_query = FakeQuery(expected)
    await mc.route(_callback_update(detail_query), _context(), expected)
    assert not detail_query.answers[-1][1]


# --- route: maint_view_item ---

@pytest.mark.asyncio
async def test_view_item_malformed_data_rejected(temp_equipment_db):
    query = FakeQuery("maint_view_item:xray")  # فقط ۲ تکه
    await mc.route(_callback_update(query), _context(), query.data)
    assert query.answers[0][1] is True


@pytest.mark.asyncio
async def test_view_item_rejects_invalid_item_key(temp_equipment_db):
    query = FakeQuery("maint_view_item:xray:not_real_key")
    await mc.route(_callback_update(query), _context(), query.data)
    assert query.answers[0][1] is True


@pytest.mark.asyncio
async def test_view_item_alerts_when_empty(temp_equipment_db):
    query = FakeQuery("maint_view_item:xray:common_failures")
    await mc.route(_callback_update(query), _context(), query.data)
    assert query.answers[0][1] is True


@pytest.mark.asyncio
async def test_view_item_sends_each_item_as_separate_message(temp_equipment_db):
    await mr.set_enabled("xray", True)
    await mr.add_item("xray", "common_failures", "text", "متن اول", None)
    await mr.add_item("xray", "common_failures", "photo", "کپشن", "file_abc")
    await mr.add_item("xray", "common_failures", "video", None, "file_xyz")
    bot = FakeBot()
    query = FakeQuery("maint_view_item:xray:common_failures", chat_id=111)

    await mc.route(_callback_update(query, bot=bot), _context(bot=bot), query.data)

    assert bot.sent_messages[0] == (111, "متن اول", None)
    assert bot.sent_messages[1] == (111, "کپشن", None)
    assert bot.sent_photos == [(111, "file_abc", None)]
    assert bot.sent_videos == [(111, "file_xyz", None)]
    assert bot.sent_messages[1] == (111, "کپشن", None)


@pytest.mark.asyncio
async def test_view_item_does_not_send_success_summary_or_extra_back_message(temp_equipment_db):
    await mr.set_enabled("xray", True)
    await mr.add_item("xray", "common_failures", "text", "متن", None)
    bot = FakeBot()
    query = FakeQuery("maint_view_item:xray:common_failures", chat_id=111)

    await mc.route(_callback_update(query, bot=bot), _context(bot=bot), query.data)

    assert bot.sent_messages == [(111, "متن", None)]



@pytest.mark.asyncio
async def test_bad_maintenance_photo_does_not_block_later_items_and_reports_partial_result(temp_equipment_db):
    await mr.set_enabled("xray", True)
    await mr.add_item("xray", "common_failures", "photo", None, "bad-file-id")
    await mr.add_item("xray", "common_failures", "video", "ویدیوی بعدی", "video-ok")

    class _PartiallyFailingBot(FakeBot):
        async def send_photo(self, chat_id, photo, caption=None):
            raise BadRequest("wrong file identifier")
    bot = _PartiallyFailingBot()
    query = FakeQuery("maint_view_item:xray:common_failures", chat_id=111)

    await mc.route(_callback_update(query, bot=bot), _context(bot=bot), query.data)

    assert bot.sent_videos == [(111, "video-ok", None)]
    assert any(text == "ویدیوی بعدی" for _, text, _ in bot.sent_messages)
    assert any(
        text == "⚠️ بخشی از محتوای این زیربخش نمایش داده نشد. لطفاً کمی بعد دوباره تلاش کنید."
        for _, text, _ in bot.sent_messages
    )
    assert all(markup is None for _, _, markup in bot.sent_messages)


@pytest.mark.asyncio
async def test_rejected_media_with_caption_is_reported_as_partial_delivery(temp_equipment_db):
    await mr.set_enabled("xray", True)
    await mr.add_item("xray", "common_failures", "photo", "کپشن مهم", "bad-photo-id")

    class _RejectingPhotoBot(FakeBot):
        async def send_photo(self, chat_id, photo, caption=None):
            raise BadRequest("wrong file identifier")

    bot = _RejectingPhotoBot()
    query = FakeQuery("maint_view_item:xray:common_failures", chat_id=111)

    await mc.route(_callback_update(query, bot=bot), _context(bot=bot), query.data)

    assert any(text == "کپشن مهم" for _, text, _ in bot.sent_messages)
    assert any(
        text == "⚠️ بخشی از محتوای این زیربخش نمایش داده نشد. لطفاً کمی بعد دوباره تلاش کنید."
        for _, text, _ in bot.sent_messages
    )
    assert all(markup is None for _, _, markup in bot.sent_messages)


@pytest.mark.asyncio
async def test_long_maintenance_caption_is_sent_as_follow_up_text(temp_equipment_db):
    await mr.set_enabled("xray", True)
    long_caption = "😀" * 600
    await mr.add_item("xray", "common_failures", "photo", long_caption, "photo-ok")
    bot = FakeBot()
    query = FakeQuery("maint_view_item:xray:common_failures", chat_id=111)

    await mc.route(_callback_update(query, bot=bot), _context(bot=bot), query.data)

    assert bot.sent_photos == [(111, "photo-ok", None)]
    assert long_caption[:100] in bot.sent_messages[0][1]



@pytest.mark.asyncio
async def test_unknown_maintenance_menu_edit_does_not_send_duplicate_menu(temp_equipment_db):
    await mr.set_enabled("xray", True)
    await mr.add_item("xray", "common_failures", "text", "متن", None)

    class _UnknownEditQuery(FakeQuery):
        async def edit_message_text(self, text, reply_markup=None):
            raise NetworkError("read timed out after Telegram may have applied the edit")

    bot = FakeBot()
    query = _UnknownEditQuery("maint_view_open:xray", chat_id=111)

    await mc.route(_callback_update(query, bot=bot), _context(bot=bot), query.data)

    assert query.answers == [(None, False)]
    assert bot.sent_messages == []



@pytest.mark.asyncio
async def test_old_view_item_callback_cannot_reveal_content_after_disable(temp_equipment_db):
    await mr.set_enabled("xray", True)
    await mr.add_item("xray", "common_failures", "text", "محتوای تعمیرات", None)
    await mr.set_enabled("xray", False)
    bot = FakeBot()
    query = FakeQuery("maint_view_item:xray:common_failures", chat_id=111)

    await mc.route(_callback_update(query, bot=bot), _context(bot=bot), query.data)

    assert query.answers and query.answers[-1][1] is True
    assert bot.sent_messages == []
    assert bot.sent_photos == []
    assert bot.sent_videos == []


@pytest.mark.asyncio
async def test_old_view_open_callback_is_rejected_after_disable(temp_equipment_db):
    await mr.set_enabled("xray", True)
    await mr.add_item("xray", "common_failures", "text", "متن", None)
    await mr.set_enabled("xray", False)
    query = FakeQuery("maint_view_open:xray")

    await mc.route(_callback_update(query), _context(), query.data)

    assert query.answers and query.answers[-1][1] is True
    assert query.edited_text is None



@pytest.mark.asyncio
async def test_long_maintenance_text_chunks_respect_chat_interval(monkeypatch):
    send_slots = []

    async def fake_wait(chat_id, interval_seconds):
        send_slots.append((chat_id, interval_seconds))

    monkeypatch.setattr(mc, "wait_for_equipment_chat_send", fake_wait)

    class _RecordingBot(FakeBot):
        async def send_message(self, chat_id, text, reply_markup=None):
            self.sent_messages.append((chat_id, text, reply_markup))
            return SimpleNamespace(message_id=300 + len(self.sent_messages))

    bot = _RecordingBot()
    result = await mc._send_text_item(
        _context(bot),
        111,
        "متن " * 3000,
        label="maintenance-rate-test",
        min_interval_seconds=3.1,
    )

    assert result.status is mc.DeliveryStatus.SENT
    assert len(bot.sent_messages) > 1
    # One attempted Rich send plus each legacy fallback chunk.
    assert send_slots == [(111, 3.1)] * (len(bot.sent_messages) + 1)


@pytest.mark.asyncio
async def test_cancelled_maintenance_text_removes_only_confirmed_chunks(monkeypatch):
    async def no_wait(_chat_id, _interval_seconds):
        return None

    monkeypatch.setattr(mc, "wait_for_equipment_chat_send", no_wait)
    second_send_started = asyncio.Event()
    never_release = asyncio.Event()

    class _BlockingChunkBot(FakeBot):
        def __init__(self):
            super().__init__()
            self.send_count = 0
            self.deleted_message_ids = []

        async def send_message(self, chat_id, text, reply_markup=None):
            self.send_count += 1
            if self.send_count == 1:
                return SimpleNamespace(message_id=801)
            second_send_started.set()
            await never_release.wait()
            return SimpleNamespace(message_id=802)

        async def delete_message(self, chat_id, message_id):
            self.deleted_message_ids.append(message_id)

    bot = _BlockingChunkBot()
    task = asyncio.create_task(
        mc._send_text_item(
            _context(bot), 111, "x" * 8193,
            label="maintenance-cancel-test", min_interval_seconds=0,
        )
    )
    await second_send_started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert bot.deleted_message_ids == [801]


@pytest.mark.asyncio
async def test_cancelled_maintenance_caption_removes_confirmed_media(monkeypatch):
    async def no_wait(_chat_id, _interval_seconds):
        return None

    monkeypatch.setattr(mc, "wait_for_equipment_chat_send", no_wait)
    caption_send_started = asyncio.Event()
    never_release = asyncio.Event()

    class _BlockingCaptionBot(FakeBot):
        def __init__(self):
            super().__init__()
            self.deleted_message_ids = []

        async def send_photo(self, chat_id, photo, caption=None):
            self.sent_photos.append((chat_id, photo, caption))
            return SimpleNamespace(message_id=901)

        async def send_message(self, chat_id, text, reply_markup=None):
            caption_send_started.set()
            await never_release.wait()
            self.sent_messages.append((chat_id, text, reply_markup))
            return SimpleNamespace(message_id=902)

        async def delete_message(self, chat_id, message_id):
            self.deleted_message_ids.append(message_id)

    bot = _BlockingCaptionBot()
    task = asyncio.create_task(
        mc._send_item(
            _context(bot), 111, ("photo", "شرح عکس", "photo-file"),
            index=1, min_interval_seconds=0,
        )
    )
    await caption_send_started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert bot.deleted_message_ids == [901]


@pytest.mark.asyncio
async def test_maintenance_content_route_uses_managed_task_and_blocks_duplicate(
    temp_equipment_db, monkeypatch,
):
    async def no_wait(_chat_id, _interval_seconds):
        return None

    monkeypatch.setattr(mc, "wait_for_equipment_chat_send", no_wait)
    await mr.set_enabled("xray", True)
    await mr.add_item("xray", "common_failures", "text", "محتوای طولانی تعمیرات", None)
    manager = ManagedOperationManager(max_active=2)

    class _ManagedApplication:
        def __init__(self):
            self.bot_data = {OPERATION_MANAGER_KEY: manager}

        def create_task(self, coroutine, *, update=None, name=None):
            return asyncio.create_task(coroutine, name=name)

    class _BlockingBot(FakeBot):
        def __init__(self):
            super().__init__()
            self.send_started = asyncio.Event()
            self.release_send = asyncio.Event()

        async def send_message(self, chat_id, text, reply_markup=None):
            self.send_started.set()
            await self.release_send.wait()
            self.sent_messages.append((chat_id, text, reply_markup))

    bot = _BlockingBot()
    context = _context(bot)
    context.application = _ManagedApplication()
    query = FakeQuery("maint_view_v:xray:common_failures")
    update = _callback_update(query, user_id=1, bot=bot)

    await mc.route(update, context, query.data)
    task = manager._tasks[1]
    await bot.send_started.wait()
    assert query.answers == [(None, False)]
    assert manager.active_count == 1

    duplicate_query = FakeQuery("maint_view_v:xray:common_failures")
    duplicate_update = _callback_update(duplicate_query, user_id=1, bot=bot)
    await mc.route(duplicate_update, context, duplicate_query.data)
    assert duplicate_query.answers and duplicate_query.answers[-1][1] is True
    assert manager.active_count == 1

    # A maintenance navigation callback must not race the active delivery
    # and reuse/delete the same Telegram message.
    navigation_query = FakeQuery("maint_view_open:xray")
    navigation_update = _callback_update(navigation_query, user_id=1, bot=bot)
    await mc.route(navigation_update, context, navigation_query.data)
    assert navigation_query.answers and navigation_query.answers[-1][1] is True
    assert navigation_query.edited_text is None

    bot.release_send.set()
    await task
    await asyncio.sleep(0)
    assert bot.sent_messages == [(111, "محتوای طولانی تعمیرات", None)]
    assert manager.active_count == 0


@pytest.mark.asyncio
async def test_busy_chat_rejects_navigation_without_waiting(temp_equipment_db):
    from bme_bot.utils.equipment_delivery import equipment_chat_delivery_session

    await mr.set_enabled("xray", True)
    await mr.add_item("xray", "common_failures", "text", "متن", None)
    query = FakeQuery("maint_view_open:xray")
    async with equipment_chat_delivery_session(111):
        await asyncio.wait_for(mc.route(_callback_update(query), _context(), query.data), timeout=1)
    assert query.answers and query.answers[-1][1] is True
    assert query.edited_text is None
