# tests/test_maintenance_admin_edit.py
#
# فاز M1. آبجکت‌های جعلی سبک‌وزن، هم‌الگو با
# test_equipment_admin_edit.py؛ دیتابیس واقعی و موقت برای maintenance_repository
# (نه mock)، عیناً همان قرارداد تست‌های موجود این پروژه.

import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import pytest
from telegram.ext import ConversationHandler

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_bot import config, equipment_tree  # noqa: E402
from bme_bot.db import admin_actions_repository, maintenance_repository as mr  # noqa: E402
from bme_bot.handlers import maintenance_admin_edit as mae  # noqa: E402
from bme_bot.handlers import maintenance_admin_media as mam  # noqa: E402
from bme_bot.handlers import maintenance_admin_sections as mas  # noqa: E402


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


class FakeQuery:
    def __init__(self, data, chat_id=111, message_id=555):
        self.data = data
        self.answers = []
        self.edited_text = None
        self.edited_reply_markup = None
        self.message = SimpleNamespace(chat_id=chat_id, message_id=message_id)

    async def answer(self, text=None, show_alert=False):
        self.answers.append((text, show_alert))

    async def edit_message_text(self, text, reply_markup=None):
        self.edited_text = text
        self.edited_reply_markup = reply_markup

    async def edit_message_reply_markup(self, reply_markup=None):
        self.edited_reply_markup = reply_markup


class FakeBot:
    def __init__(self):
        self.sent_messages = []
        self.edited_texts = []

    async def send_message(self, chat_id, text, reply_markup=None):
        self.sent_messages.append((chat_id, text, reply_markup))

    async def edit_message_text(self, chat_id, message_id, text, reply_markup=None):
        self.edited_texts.append((chat_id, message_id, text, reply_markup))


def _callback_update(query, user_id=42):
    chat_id = getattr(getattr(query, "message", None), "chat_id", None)
    return SimpleNamespace(
        callback_query=query,
        effective_user=SimpleNamespace(id=user_id),
        effective_chat=SimpleNamespace(id=chat_id) if chat_id is not None else None,
    )


def _message_update(user_id=42, chat_id=111, text=None, photo=None, video=None, caption=None, entities=None, caption_entities=None):
    message = SimpleNamespace(text=text, photo=photo, video=video, caption=caption, entities=entities or [], caption_entities=caption_entities or [], reply_text=AsyncMock())
    return SimpleNamespace(
        message=message, effective_message=message,
        effective_user=SimpleNamespace(id=user_id), effective_chat=SimpleNamespace(id=chat_id),
    )


def _context(bot=None, user_data=None):
    return SimpleNamespace(bot=bot or FakeBot(), user_data=user_data if user_data is not None else {})


def _flatten(markup):
    return [btn.callback_data for row in markup.inline_keyboard for btn in row]


def _button_texts(markup):
    return [btn.text for row in markup.inline_keyboard for btn in row]


@pytest.fixture(autouse=True)
def _admin(monkeypatch):
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["42"])


@pytest.fixture(autouse=True)
def _log_action_mock(monkeypatch):
    mock = AsyncMock()
    monkeypatch.setattr(admin_actions_repository, "log_action", mock)
    return mock


# --- start_admin_menu ---

@pytest.mark.asyncio
async def test_non_admin_cannot_open_admin_menu(temp_equipment_db, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["999"])
    query = FakeQuery("maint_admin_open:xray")
    result = await mae.start_admin_menu(_callback_update(query, user_id=42), _context())

    assert result == ConversationHandler.END
    assert query.answers[0][1] is True


@pytest.mark.asyncio
async def test_fabricated_device_rejected(temp_equipment_db):
    query = FakeQuery("maint_admin_open:not_a_real_device")
    result = await mae.start_admin_menu(_callback_update(query), _context())

    assert result == ConversationHandler.END
    assert "یافت نشد" in query.answers[0][0]


@pytest.mark.asyncio
async def test_valid_open_shows_disabled_status_and_empty_counts(temp_equipment_db):
    query = FakeQuery("maint_admin_open:xray")
    result = await mae.start_admin_menu(_callback_update(query), _context())

    assert result == mae.MENU
    assert "غیرفعال" in query.edited_text
    button_texts = _button_texts(query.edited_reply_markup)
    assert any("خالی" in t for t in button_texts)
    callback_datas = _flatten(query.edited_reply_markup)
    assert "maint_admin_set_enabled:xray:1:0" in callback_datas
    assert "mi:xray:common_failures" in callback_datas
    assert "maint_admin_exit:xray" in callback_datas


@pytest.mark.asyncio
async def test_valid_open_shows_enabled_status_and_item_counts(temp_equipment_db):
    await mr.set_enabled("xray", True)
    await mr.add_item("xray", "spare_parts", "text", "قطعه", None)
    query = FakeQuery("maint_admin_open:xray")

    await mae.start_admin_menu(_callback_update(query), _context())

    assert "فعال ✅" in query.edited_text
    button_texts = _button_texts(query.edited_reply_markup)
    assert any("1 آیتم" in t for t in button_texts)


# --- toggle_enabled ---

@pytest.mark.asyncio
async def test_admin_item_list_is_paginated(temp_equipment_db):
    for index in range(13):
        await mr.add_item("xray", "common_failures", "text", f"مورد {index}", None)

    first_query = FakeQuery("maint_admin_item:xray:common_failures")
    first_result = await mae.show_item_menu(_callback_update(first_query), _context())
    assert first_result == mae.MENU
    first_callbacks = _flatten(first_query.edited_reply_markup)
    assert len([value for value in first_callbacks if value.startswith("maint_admin_select:")]) == 12
    assert "p:xray:common_failures:1" in first_callbacks
    assert "صفحه 1 از 2" in first_query.edited_text

    second_query = FakeQuery("p:xray:common_failures:1")
    second_result = await mae.show_item_menu_page(_callback_update(second_query), _context())
    assert second_result == mae.MENU
    second_callbacks = _flatten(second_query.edited_reply_markup)
    assert len([value for value in second_callbacks if value.startswith("maint_admin_select:")]) == 1
    assert "صفحه 2 از 2" in second_query.edited_text


@pytest.mark.asyncio
async def test_existing_maintenance_state_rejects_updates_from_another_chat(temp_equipment_db):
    context = _context(user_data={
        "maint_admin_pending": {"kind": "edit", "chat_id": 222, "device": "xray"},
    })
    query = FakeQuery("maint_admin_item:xray:common_failures", chat_id=111)

    update = _callback_update(query)
    update.effective_chat = SimpleNamespace(id=111)
    result = await mae.show_item_menu(update, context)

    assert result == ConversationHandler.END
    assert query.answers[-1][1] is True
    assert "گفت‌وگوی دیگری" in query.answers[-1][0]
    assert context.user_data["maint_admin_pending"]["chat_id"] == 222
    assert not query.edited_text


@pytest.mark.asyncio
async def test_delete_confirmation_cannot_be_overwritten_from_another_chat(temp_equipment_db):
    context = _context(user_data={
        "maint_admin_delete_pending": {
            "token": "delete-token", "chat_id": 222, "message_id": 555,
        },
    })
    query = FakeQuery("maint_admin_item:xray:common_failures", chat_id=111)
    update = _callback_update(query)
    update.effective_chat = SimpleNamespace(id=111)

    result = await mae.show_item_menu(update, context)

    assert result == ConversationHandler.END
    assert query.answers[-1][1] is True
    assert context.user_data["maint_admin_delete_pending"]["chat_id"] == 222
    assert not query.edited_text


@pytest.mark.asyncio
async def test_cancel_in_another_chat_does_not_clear_pending_maintenance_edit(temp_equipment_db):
    context = _context(user_data={
        "maint_admin_pending": {"kind": "edit", "chat_id": 222, "device": "xray"},
    })
    update = _message_update(chat_id=111, text="/cancel")

    result = await mae.cancel(update, context)

    assert result == ConversationHandler.END
    assert context.user_data["maint_admin_pending"]["chat_id"] == 222
    update.message.reply_text.assert_awaited_once()
    assert "گفت‌وگوی دیگری" in update.message.reply_text.await_args.args[0]


@pytest.mark.asyncio
async def test_admin_management_does_not_overwrite_pending_edit_in_another_chat(temp_equipment_db):
    context = _context(user_data={
        "maint_admin_pending": {"kind": "edit", "chat_id": 222, "device": "xray"},
    })
    query = FakeQuery("maint_admin_open:xray", chat_id=111)

    result = await mae.start_admin_menu(_callback_update(query), context)

    assert result == ConversationHandler.END
    assert query.answers[-1][1] is True
    assert context.user_data["maint_admin_pending"]["chat_id"] == 222


@pytest.mark.asyncio
async def test_toggle_enabled_turns_on_and_logs(temp_equipment_db, _log_action_mock):
    query = FakeQuery("maint_admin_set_enabled:xray:1:0")
    result = await mae.toggle_enabled(_callback_update(query), _context())

    assert result == mae.MENU
    assert await mr.is_enabled("xray") is True
    _log_action_mock.assert_awaited_once()
    assert _log_action_mock.await_args.args == (42, "set_maintenance_enabled")
    assert _log_action_mock.await_args.kwargs["target"] == "xray:on"
    assert _log_action_mock.await_args.kwargs["operation_id"]


@pytest.mark.asyncio
async def test_replayed_toggle_callback_is_acknowledged_as_saved_not_stale(
    temp_equipment_db, monkeypatch,
):
    monkeypatch.setattr(
        mae, "flush_pending_admin_audits",
        AsyncMock(return_value={"logged": 1, "pending": 0}),
    )
    query = FakeQuery("maint_admin_set_enabled:xray:1:0")
    query.id = "same-toggle-callback-id"
    update = _callback_update(query)
    context = _context()

    first = await mae.toggle_enabled(update, context)
    assert first == mae.MENU
    assert await mr.is_enabled("xray") is True

    second = await mae.toggle_enabled(update, context)

    assert second == mae.MENU
    assert await mr.is_enabled("xray") is True  # replay did not flip the state twice
    assert "به‌روزرسانی شد" in (query.answers[-1][0] or "")
    assert "قدیمی" not in (query.answers[-1][0] or "")


@pytest.mark.asyncio
async def test_toggle_enabled_turns_off_when_already_on(temp_equipment_db):
    await mr.set_enabled("xray", True)
    query = FakeQuery("maint_admin_set_enabled:xray:0:1")

    await mae.toggle_enabled(_callback_update(query), _context())

    assert await mr.is_enabled("xray") is False


@pytest.mark.asyncio
async def test_toggle_enabled_rejects_fabricated_device(temp_equipment_db):
    query = FakeQuery("maint_admin_set_enabled:not_real:1:0")
    result = await mae.toggle_enabled(_callback_update(query), _context())
    assert result == ConversationHandler.END


# --- show_item_menu ---

@pytest.mark.asyncio
async def test_show_item_menu_malformed_data_rejected(temp_equipment_db):
    query = FakeQuery("maint_admin_item:xray")  # فقط ۲ تکه
    result = await mae.show_item_menu(_callback_update(query), _context())
    assert result == ConversationHandler.END
    assert "یافت نشد" in query.answers[0][0]


@pytest.mark.asyncio
async def test_show_item_menu_invalid_item_key_rejected(temp_equipment_db):
    query = FakeQuery("maint_admin_item:xray:not_a_real_key")
    result = await mae.show_item_menu(_callback_update(query), _context())
    assert result == ConversationHandler.END


@pytest.mark.asyncio
async def test_show_item_menu_no_clear_button_when_empty(temp_equipment_db):
    query = FakeQuery("maint_admin_item:xray:common_failures")
    result = await mae.show_item_menu(_callback_update(query), _context())

    assert result == mae.MENU
    callback_datas = _flatten(query.edited_reply_markup)
    assert not any(cd.startswith("c:") for cd in callback_datas)
    assert "a:xray:common_failures:t" in callback_datas


@pytest.mark.asyncio
async def test_show_item_menu_has_clear_button_when_populated(temp_equipment_db):
    await mr.add_item("xray", "common_failures", "text", "یک خرابی", None)
    query = FakeQuery("maint_admin_item:xray:common_failures")

    await mae.show_item_menu(_callback_update(query), _context())

    callback_datas = _flatten(query.edited_reply_markup)
    assert "c:xray:common_failures" in callback_datas


# --- per-item management: revision-bound selection, edit preview, and delete confirmation ---

@pytest.mark.asyncio
async def test_item_menu_exposes_stable_item_selection_callbacks(temp_equipment_db):
    await mr.add_item("xray", "common_failures", "text", "خرابی اول", None)
    query = FakeQuery("maint_admin_item:xray:common_failures")

    await mae.show_item_menu(_callback_update(query), _context())

    callback_datas = _flatten(query.edited_reply_markup)
    assert "maint_admin_select:1:1" in callback_datas


@pytest.mark.asyncio
async def test_selected_item_menu_offers_edit_and_single_delete(temp_equipment_db):
    await mr.add_item("xray", "common_failures", "text", "خرابی اول", None)
    query = FakeQuery("maint_admin_select:1:1")

    result = await mae.show_selected_item_menu(_callback_update(query), _context())

    assert result == mae.MENU
    assert "خرابی اول" in query.edited_text
    callback_datas = _flatten(query.edited_reply_markup)
    assert "maint_admin_edit_item:1:1" in callback_datas
    assert "maint_admin_delete_ask:1:1" in callback_datas


@pytest.mark.asyncio
async def test_edit_item_requires_preview_confirmation_and_logs(temp_equipment_db, _log_action_mock):
    await mr.add_item("xray", "common_failures", "text", "متن قبلی", None)
    context = _context()
    start_query = FakeQuery("maint_admin_edit_item:1:1")

    state = await mae.start_edit_item(_callback_update(start_query), context)
    assert state == mae.AWAITING_EDIT_TEXT

    update = _message_update(text="متن اصلاح‌شده")
    state = await mae.receive_edit_item_text(update, context)
    assert state == mae.AWAITING_EDIT_CONFIRM
    preview_markup = update.message.reply_text.await_args.kwargs["reply_markup"]
    confirm_callback = _flatten(preview_markup)[0]
    assert confirm_callback.startswith("maint_admin_edit_confirm:")

    confirm_query = FakeQuery(confirm_callback, message_id=555)
    result = await mae.confirm_edit_item(_callback_update(confirm_query), context)

    assert result == mae.MENU
    assert await mr.get_items("xray", "common_failures") == [("text", "متن اصلاح‌شده", None)]
    _log_action_mock.assert_awaited_once()
    assert _log_action_mock.await_args.args == (42, "edit_maintenance_item")
    assert "maint_admin_pending" not in context.user_data


@pytest.mark.asyncio
async def test_maintenance_edit_preserves_telegram_bold_entities(temp_equipment_db):
    await mr.add_item("xray", "common_failures", "text", "متن قبلی", None)
    context = _context(user_data={
        "maint_admin_pending": {
            "kind": "edit", "device": "xray", "item_key": "common_failures",
            "item_id": 1, "expected_revision": 1, "chat_id": 111, "message_id": 555,
        },
    })
    update = _message_update(
        text="متن برجسته",
        entities=[SimpleNamespace(type="bold", offset=4, length=7)],
    )

    result = await mae.receive_edit_item_text(update, context)

    assert result == mae.AWAITING_EDIT_CONFIRM
    assert context.user_data["maint_admin_pending"]["pending_text"] == "متن **برجسته**"


@pytest.mark.asyncio
async def test_replayed_maintenance_edit_is_reported_as_already_saved(temp_equipment_db, _log_action_mock):
    await mr.add_item("xray", "common_failures", "text", "متن اولیه", None)
    items = await mr.get_items_with_ids("xray", "common_failures")
    item_id, _kind, _text, _file_id, _order, revision = items[0]

    operation_id = "maintenance-edit-confirm-replay"
    committed = await mr.update_item_text(
        "xray", "common_failures", item_id, "متن ذخیره‌شده",
        expected_revision=revision, operation_id=operation_id, admin_id=42,
    )
    assert committed is True

    query = FakeQuery("maint_admin_edit_confirm:edit-token", chat_id=111, message_id=777)
    context = _context(user_data={
        "maint_admin_pending": {
            "kind": "edit", "device": "xray", "item_key": "common_failures",
            "item_id": item_id, "expected_revision": revision,
            "pending_text": "متن ذخیره‌شده", "confirmation_token": "edit-token",
            "confirmation_message_id": 777, "operation_id": operation_id,
            "chat_id": 111, "message_id": 555,
        },
    })

    result = await mae.confirm_edit_item(_callback_update(query), context)

    assert result == mae.MENU
    assert await mr.get_items("xray", "common_failures") == [("text", "متن ذخیره‌شده", None)]
    assert "منقضی" not in (query.answers[-1][0] or "")
    assert "موفقیت" in (query.answers[-1][0] or "")
    assert "maint_admin_pending" not in context.user_data
    _log_action_mock.assert_awaited_once()


@pytest.mark.asyncio
async def test_stale_edit_preview_cannot_overwrite_newer_section_content(temp_equipment_db):
    await mr.add_item("xray", "common_failures", "text", "متن اصلی", None)
    context = _context()
    await mae.start_edit_item(_callback_update(FakeQuery("maint_admin_edit_item:1:1")), context)
    update = _message_update(text="ویرایش منسوخ")
    await mae.receive_edit_item_text(update, context)
    confirm_callback = _flatten(update.message.reply_text.await_args.kwargs["reply_markup"])[0]

    await mr.add_item("xray", "common_failures", "text", "آیتم هم‌زمان", None)
    confirm_query = FakeQuery(confirm_callback)
    result = await mae.confirm_edit_item(_callback_update(confirm_query), context)

    assert result == mae.MENU
    assert await mr.get_items("xray", "common_failures") == [
        ("text", "متن اصلی", None), ("text", "آیتم هم‌زمان", None),
    ]
    assert confirm_query.answers[-1][1] is True


@pytest.mark.asyncio
async def test_old_edit_confirmation_token_cannot_save_current_preview(temp_equipment_db):
    await mr.add_item("xray", "common_failures", "text", "متن اصلی", None)
    context = _context()
    await mae.start_edit_item(_callback_update(FakeQuery("maint_admin_edit_item:1:1")), context)
    update = _message_update(text="متن جدید")
    await mae.receive_edit_item_text(update, context)

    query = FakeQuery("maint_admin_edit_confirm:older-token")
    result = await mae.confirm_edit_item(_callback_update(query), context)

    assert result == mae.AWAITING_EDIT_CONFIRM
    assert await mr.get_items("xray", "common_failures") == [("text", "متن اصلی", None)]
    assert query.answers[-1][1] is True


@pytest.mark.asyncio
async def test_single_item_delete_requires_confirmation_and_preserves_other_items(temp_equipment_db, _log_action_mock):
    await mr.add_item("xray", "common_failures", "text", "اول", None)
    await mr.add_item("xray", "common_failures", "text", "دوم", None)
    first = (await mr.get_items_with_ids("xray", "common_failures"))[0]
    item_id, revision = first[0], first[-1]
    context = _context()

    state = await mae.ask_delete_item_confirm(
        _callback_update(FakeQuery(f"maint_admin_delete_ask:{item_id}:{revision}")),
        context,
    )
    assert state == mae.AWAITING_DELETE_CONFIRM
    token = context.user_data["maint_admin_delete_pending"]["token"]

    query = FakeQuery(f"maint_admin_delete_confirm:{token}", message_id=555)
    result = await mae.confirm_delete_item(_callback_update(query), context)

    assert result == mae.MENU
    assert await mr.get_items("xray", "common_failures") == [("text", "دوم", None)]
    remaining = await mr.get_items_with_ids("xray", "common_failures")
    assert remaining[0][4] == 0
    _log_action_mock.assert_awaited_once()
    assert _log_action_mock.await_args.args == (42, "delete_maintenance_item")


@pytest.mark.asyncio
async def test_stale_single_item_delete_confirmation_does_not_remove_content(temp_equipment_db):
    await mr.add_item("xray", "common_failures", "text", "اول", None)
    first = (await mr.get_items_with_ids("xray", "common_failures"))[0]
    item_id, revision = first[0], first[-1]
    context = _context()

    await mae.ask_delete_item_confirm(
        _callback_update(FakeQuery(f"maint_admin_delete_ask:{item_id}:{revision}")),
        context,
    )
    token = context.user_data["maint_admin_delete_pending"]["token"]
    await mr.add_item("xray", "common_failures", "text", "دوم", None)

    query = FakeQuery(f"maint_admin_delete_confirm:{token}", message_id=555)
    result = await mae.confirm_delete_item(_callback_update(query), context)

    assert result == mae.MENU
    assert await mr.get_items("xray", "common_failures") == [
        ("text", "اول", None), ("text", "دوم", None),
    ]
    assert query.answers[-1][1] is True


# --- start_add_item ---

@pytest.mark.asyncio
async def test_start_add_item_text_stores_pending_and_moves_to_awaiting_text(temp_equipment_db):
    query = FakeQuery("maint_admin_add:xray:common_failures:text", chat_id=111, message_id=555)
    context = _context()

    result = await mae.start_add_item(_callback_update(query), context)

    assert result == mae.AWAITING_TEXT
    pending = context.user_data["maint_admin_pending"]
    assert {key: pending[key] for key in ("device", "item_key", "content_type", "chat_id", "message_id")} == {
        "device": "xray", "item_key": "common_failures", "content_type": "text",
        "chat_id": 111, "message_id": 555,
    }
    assert pending["operation_id"]
    assert "متن این آیتم" in query.edited_text


@pytest.mark.asyncio
async def test_start_add_item_photo_moves_to_awaiting_photo(temp_equipment_db):
    query = FakeQuery("maint_admin_add:xray:common_failures:photo")
    result = await mae.start_add_item(_callback_update(query), _context())
    assert result == mae.AWAITING_PHOTO


@pytest.mark.asyncio
async def test_start_add_item_video_moves_to_awaiting_video(temp_equipment_db):
    query = FakeQuery("maint_admin_add:xray:common_failures:video")
    result = await mae.start_add_item(_callback_update(query), _context())
    assert result == mae.AWAITING_VIDEO


@pytest.mark.asyncio
async def test_start_add_item_rejects_invalid_content_type(temp_equipment_db):
    query = FakeQuery("maint_admin_add:xray:common_failures:audio")
    result = await mae.start_add_item(_callback_update(query), _context())
    assert result == ConversationHandler.END


@pytest.mark.asyncio
async def test_start_add_item_rejects_invalid_item_key(temp_equipment_db):
    query = FakeQuery("maint_admin_add:xray:not_real:text")
    result = await mae.start_add_item(_callback_update(query), _context())
    assert result == ConversationHandler.END


# --- receive_text_item / receive_photo_item / receive_video_item ---

@pytest.mark.asyncio
async def test_receive_text_item_requires_preview_confirmation_before_saving(temp_equipment_db, _log_action_mock):
    bot = FakeBot()
    context = _context(bot=bot, user_data={
        "maint_admin_pending": {"kind": "add", "device": "xray", "item_key": "common_failures",
                                "content_type": "text", "chat_id": 111, "message_id": 555},
    })
    update = _message_update(text="متن جدید آیتم")
    update.message.reply_text.return_value = SimpleNamespace(message_id=777)

    result = await mae.receive_text_item(update, context)

    assert result == mae.AWAITING_ADD_CONFIRM
    assert await mr.get_items("xray", "common_failures") == []
    assert not _log_action_mock.await_count
    preview_markup = update.message.reply_text.await_args.kwargs["reply_markup"]
    confirm_callback, cancel_callback = _flatten(preview_markup)
    assert confirm_callback.startswith("maint_admin_add_confirm:")
    assert cancel_callback.startswith("maint_admin_add_cancel:")
    assert context.user_data["maint_admin_pending"]["pending_text"] == "متن جدید آیتم"

    confirm_query = FakeQuery(confirm_callback, chat_id=111, message_id=777)
    result = await mae.confirm_add_item(_callback_update(confirm_query), context)

    assert result == mae.MENU
    assert await mr.get_items("xray", "common_failures") == [("text", "متن جدید آیتم", None)]
    _log_action_mock.assert_awaited_once()
    assert _log_action_mock.await_args.args == (42, "add_maintenance_item")
    assert _log_action_mock.await_args.kwargs["target"] == "xray:common_failures:text"
    assert _log_action_mock.await_args.kwargs["operation_id"]
    assert "maint_admin_pending" not in context.user_data
    assert "ذخیره" in confirm_query.answers[-1][0]
    assert bot.edited_texts and bot.edited_texts[0][:2] == (111, 555)


@pytest.mark.asyncio
async def test_receive_photo_item_uses_largest_resolution_and_waits_for_confirmation(temp_equipment_db):
    context = _context(user_data={
        "maint_admin_pending": {"kind": "add", "device": "xray", "item_key": "spare_parts",
                                "content_type": "photo", "chat_id": 111, "message_id": 555},
    })
    photos = [
        SimpleNamespace(file_id="small", width=90, height=90, file_size=1000),
        SimpleNamespace(file_id="large", width=800, height=800, file_size=40000),
    ]
    update = _message_update(photo=photos, caption="کپشن عکس")
    update.message.reply_text.return_value = SimpleNamespace(message_id=778)

    result = await mae.receive_photo_item(update, context)

    assert result == mae.AWAITING_ADD_CONFIRM
    assert await mr.get_items("xray", "spare_parts") == []
    assert context.user_data["maint_admin_pending"]["pending_file_id"] == "large"
    confirm_callback = _flatten(update.message.reply_text.await_args.kwargs["reply_markup"])[0]
    confirm_query = FakeQuery(confirm_callback, chat_id=111, message_id=778)
    await mae.confirm_add_item(_callback_update(confirm_query), context)

    items = await mr.get_items("xray", "spare_parts")
    assert items == [("photo", "کپشن عکس", "large")]


@pytest.mark.asyncio
async def test_receive_video_item_waits_for_confirmation_and_saves_file_id_and_caption(temp_equipment_db):
    context = _context(user_data={
        "maint_admin_pending": {"kind": "add", "device": "xray", "item_key": "spare_parts",
                                "content_type": "video", "chat_id": 111, "message_id": 555},
    })
    update = _message_update(video=SimpleNamespace(file_id="vid123"), caption=None)
    update.message.reply_text.return_value = SimpleNamespace(message_id=779)

    result = await mae.receive_video_item(update, context)

    assert result == mae.AWAITING_ADD_CONFIRM
    assert await mr.get_items("xray", "spare_parts") == []
    confirm_callback = _flatten(update.message.reply_text.await_args.kwargs["reply_markup"])[0]
    confirm_query = FakeQuery(confirm_callback, chat_id=111, message_id=779)
    await mae.confirm_add_item(_callback_update(confirm_query), context)

    items = await mr.get_items("xray", "spare_parts")
    assert items == [("video", None, "vid123")]


@pytest.mark.asyncio
async def test_receive_video_item_uses_effective_message_when_message_is_none(temp_equipment_db):
    context = _context(user_data={
        "maint_admin_pending": {"kind": "add", "device": "xray", "item_key": "spare_parts",
                                "content_type": "video", "chat_id": 111, "message_id": 555},
    })
    update = _message_update(video=SimpleNamespace(file_id="vid-effective"), caption=None)
    effective_message = update.effective_message
    update.message = None
    effective_message.reply_text.return_value = SimpleNamespace(message_id=780)

    result = await mae.receive_video_item(update, context)

    assert result == mae.AWAITING_ADD_CONFIRM
    assert context.user_data["maint_admin_pending"]["pending_file_id"] == "vid-effective"
    assert await mr.get_items("xray", "spare_parts") == []


@pytest.mark.asyncio
async def test_cancel_add_confirmation_does_not_save_content(temp_equipment_db):
    context = _context(user_data={
        "maint_admin_pending": {"kind": "add", "device": "xray", "item_key": "common_failures",
                                "content_type": "text", "chat_id": 111, "message_id": 555},
    })
    update = _message_update(text="نباید ذخیره شود")
    update.message.reply_text.return_value = SimpleNamespace(message_id=780)
    assert await mae.receive_text_item(update, context) == mae.AWAITING_ADD_CONFIRM
    cancel_callback = _flatten(update.message.reply_text.await_args.kwargs["reply_markup"])[1]

    query = FakeQuery(cancel_callback, chat_id=111, message_id=780)
    result = await mae.cancel_add_item(_callback_update(query), context)

    assert result == mae.MENU
    assert await mr.get_items("xray", "common_failures") == []
    assert "maint_admin_pending" not in context.user_data
    assert "لغو" in query.answers[-1][0]


@pytest.mark.asyncio
async def test_failed_replacement_preview_keeps_previous_draft_confirmable(temp_equipment_db):
    context = _context(user_data={
        "maint_admin_pending": {
            "kind": "add", "device": "xray", "item_key": "common_failures",
            "content_type": "text", "chat_id": 111, "message_id": 555,
            "pending_text": "پیش‌نویس قبلی", "pending_file_id": None,
            "confirmation_token": "previous-token", "confirmation_message_id": 888,
            "confirmation_chat_id": 111, "operation_id": "previous-operation",
        },
    })
    update = _message_update(text="پیش‌نویس جایگزین")
    update.message.reply_text.side_effect = [
        RuntimeError("simulated Telegram preview failure"),
        SimpleNamespace(message_id=999),
    ]

    result = await mae.receive_text_item(update, context)

    assert result == mae.AWAITING_ADD_CONFIRM
    assert context.user_data["maint_admin_pending"]["pending_text"] == "پیش‌نویس قبلی"
    assert context.user_data["maint_admin_pending"]["confirmation_token"] == "previous-token"
    assert await mr.get_items("xray", "common_failures") == []

    old_query = FakeQuery("maint_admin_add_confirm:previous-token", chat_id=111, message_id=888)
    result = await mae.confirm_add_item(_callback_update(old_query), context)

    assert result == mae.MENU
    assert await mr.get_items("xray", "common_failures") == [("text", "پیش‌نویس قبلی", None)]


@pytest.mark.asyncio
async def test_old_add_confirmation_cannot_save_replacement_draft(temp_equipment_db):
    context = _context(user_data={
        "maint_admin_pending": {"kind": "add", "device": "xray", "item_key": "common_failures",
                                "content_type": "text", "chat_id": 111, "message_id": 555},
    })
    first = _message_update(text="نسخهٔ اول")
    first.message.reply_text.return_value = SimpleNamespace(message_id=781)
    await mae.receive_text_item(first, context)
    old_confirm = _flatten(first.message.reply_text.await_args.kwargs["reply_markup"])[0]

    second = _message_update(text="نسخهٔ دوم")
    second.message.reply_text.return_value = SimpleNamespace(message_id=782)
    await mae.receive_text_item(second, context)
    new_confirm = _flatten(second.message.reply_text.await_args.kwargs["reply_markup"])[0]
    assert old_confirm != new_confirm

    stale_query = FakeQuery(old_confirm, chat_id=111, message_id=781)
    result = await mae.confirm_add_item(_callback_update(stale_query), context)
    assert result == mae.AWAITING_ADD_CONFIRM
    assert await mr.get_items("xray", "common_failures") == []

    current_query = FakeQuery(new_confirm, chat_id=111, message_id=782)
    await mae.confirm_add_item(_callback_update(current_query), context)
    assert await mr.get_items("xray", "common_failures") == [("text", "نسخهٔ دوم", None)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reminder,content_type",
    [
        (mae.remind_photo_needed, "photo"),
        (mae.remind_video_needed, "video"),
    ],
)
async def test_media_add_menu_button_cancels_pending_upload(temp_equipment_db, reminder, content_type):
    bot = FakeBot()
    context = _context(bot=bot, user_data={
        "maint_admin_pending": {
            "kind": "add", "device": "xray", "item_key": "spare_parts",
            "content_type": content_type, "chat_id": 111, "message_id": 555,
        },
    })
    update = _message_update(text="بازگشت به صفحه قبل  ⬅️")

    result = await reminder(update, context)

    assert result == mae.MENU
    assert await mr.get_items("xray", "spare_parts") == []
    assert "maint_admin_pending" not in context.user_data
    assert "لغو شد" in update.message.reply_text.await_args.args[0]
    assert bot.edited_texts and bot.edited_texts[0][:2] == (111, 555)


@pytest.mark.asyncio
async def test_add_menu_button_cancels_instead_of_becoming_content(temp_equipment_db):
    bot = FakeBot()
    context = _context(bot=bot, user_data={
        "maint_admin_pending": {"kind": "add", "device": "xray", "item_key": "common_failures",
                                "content_type": "text", "chat_id": 111, "message_id": 555},
    })
    update = _message_update(text="بازگشت به صفحه قبل  ⬅️")

    result = await mae.receive_text_item(update, context)

    assert result == mae.MENU
    assert await mr.get_items("xray", "common_failures") == []
    assert "maint_admin_pending" not in context.user_data
    assert "لغو شد" in update.message.reply_text.await_args.args[0]
    assert bot.edited_texts and bot.edited_texts[0][:2] == (111, 555)


@pytest.mark.asyncio
async def test_edit_menu_button_cancels_instead_of_replacing_content(temp_equipment_db):
    await mr.add_item("xray", "common_failures", "text", "متن اصلی", None)
    bot = FakeBot()
    context = _context(bot=bot, user_data={
        "maint_admin_pending": {
            "kind": "edit", "device": "xray", "item_key": "common_failures",
            "item_id": 1, "content_type": "text", "expected_revision": 1,
            "chat_id": 111, "message_id": 555,
        },
    })
    update = _message_update(text="بازگشت به صفحه قبل  ⬅️")

    result = await mae.receive_edit_item_text(update, context)

    assert result == mae.MENU
    assert await mr.get_items("xray", "common_failures") == [("text", "متن اصلی", None)]
    assert "maint_admin_pending" not in context.user_data
    assert "لغو شد" in update.message.reply_text.await_args.args[0]
    assert bot.edited_texts and bot.edited_texts[0][:2] == (111, 555)


@pytest.mark.asyncio
async def test_receive_text_item_without_pending_state_shows_internal_error(temp_equipment_db):
    context = _context(user_data={})
    update = _message_update(text="متن")

    result = await mae.receive_text_item(update, context)

    assert result == ConversationHandler.END
    update.message.reply_text.assert_awaited_once()
    assert "منقضی" in update.message.reply_text.await_args.args[0]


@pytest.mark.asyncio
async def test_confirm_add_succeeds_if_menu_refresh_fails(temp_equipment_db):
    class FailingBot(FakeBot):
        async def edit_message_text(self, chat_id, message_id, text, reply_markup=None):
            raise RuntimeError("simulated: message too old")

    context = _context(bot=FailingBot(), user_data={
        "maint_admin_pending": {"kind": "add", "device": "xray", "item_key": "common_failures",
                                "content_type": "text", "chat_id": 111, "message_id": 555},
    })
    update = _message_update(text="متن جدید")
    update.message.reply_text.return_value = SimpleNamespace(message_id=783)

    result = await mae.receive_text_item(update, context)
    assert result == mae.AWAITING_ADD_CONFIRM
    confirm_callback = _flatten(update.message.reply_text.await_args.kwargs["reply_markup"])[0]
    query = FakeQuery(confirm_callback, chat_id=111, message_id=783)

    result = await mae.confirm_add_item(_callback_update(query), context)

    assert result == mae.MENU
    items = await mr.get_items("xray", "common_failures")
    assert items == [("text", "متن جدید", None)]
    assert context.bot.sent_messages  # fallback to a fresh menu message


# --- ask_clear_confirm / do_clear / cancel_clear ---

@pytest.mark.asyncio
async def test_ask_clear_confirm_shows_count_and_two_buttons(temp_equipment_db):
    await mr.add_item("xray", "common_failures", "text", "a", None)
    await mr.add_item("xray", "common_failures", "text", "b", None)
    query = FakeQuery("maint_admin_clear_ask:xray:common_failures")

    result = await mae.ask_clear_confirm(_callback_update(query), _context())

    assert result == mae.MENU
    assert "2 آیتم" in query.edited_text
    callback_datas = _flatten(query.edited_reply_markup)
    assert "d:xray:common_failures:2" in callback_datas
    assert "n:xray:common_failures" in callback_datas


@pytest.mark.asyncio
async def test_do_clear_removes_items_and_logs(temp_equipment_db, _log_action_mock):
    await mr.add_item("xray", "common_failures", "text", "a", None)
    query = FakeQuery("maint_admin_clear_do:xray:common_failures:1")

    result = await mae.do_clear(_callback_update(query), _context())

    assert result == mae.MENU
    assert await mr.get_items("xray", "common_failures") == []
    _log_action_mock.assert_awaited_once()
    assert _log_action_mock.await_args.args == (42, "clear_maintenance_item")
    assert _log_action_mock.await_args.kwargs["target"] == "xray:common_failures"
    assert _log_action_mock.await_args.kwargs["operation_id"]


@pytest.mark.asyncio
async def test_cancel_clear_leaves_items_untouched(temp_equipment_db):
    await mr.add_item("xray", "common_failures", "text", "a", None)
    query = FakeQuery("maint_admin_clear_no:xray:common_failures")

    result = await mae.cancel_clear(_callback_update(query), _context())

    assert result == mae.MENU
    assert await mr.get_items("xray", "common_failures") != []


# --- exit_to_device ---

@pytest.mark.asyncio
async def test_exit_to_device_ends_conversation_and_clears_pending(temp_equipment_db):
    query = FakeQuery("maint_admin_exit:xray")
    context = _context(user_data={"maint_admin_pending": {"device": "xray"}})

    result = await mae.exit_to_device(_callback_update(query), context)

    assert result == ConversationHandler.END
    assert "maint_admin_pending" not in context.user_data
    # ادمین باز هم دکمه‌ی مدیریت را روی صفحه‌ی دستگاه می‌بیند
    callback_datas = _flatten(query.edited_reply_markup)
    assert "maint_admin_open:xray" in callback_datas


@pytest.mark.asyncio
async def test_exit_to_device_clears_all_pending_confirmation_keyboards(temp_equipment_db):
    bot = SimpleNamespace(edit_message_reply_markup=AsyncMock())
    context = _context(
        bot=bot,
        user_data={
            "maint_admin_pending": {
                "chat_id": 111, "message_id": 550,
                "confirmation_chat_id": 111, "confirmation_message_id": 551,
            },
            "maint_admin_delete_pending": {"chat_id": 111, "message_id": 552},
            "maint_admin_section_delete_pending": {"chat_id": 111, "message_id": 553},
        },
    )
    query = FakeQuery("maint_admin_exit:xray")

    result = await mae.exit_to_device(_callback_update(query), context)

    assert result == ConversationHandler.END
    assert bot.edit_message_reply_markup.await_args_list == [
        call(chat_id=111, message_id=551, reply_markup=None),
        call(chat_id=111, message_id=552, reply_markup=None),
        call(chat_id=111, message_id=553, reply_markup=None),
    ]
    assert not any(key in context.user_data for key in (
        "maint_admin_pending",
        "maint_admin_delete_pending",
        "maint_admin_section_delete_pending",
    ))


@pytest.mark.asyncio
async def test_exit_to_device_rejects_fabricated_device(temp_equipment_db):
    query = FakeQuery("maint_admin_exit:not_real")
    result = await mae.exit_to_device(_callback_update(query), _context())
    assert result == ConversationHandler.END


# --- cancel + timeout ---

@pytest.mark.asyncio
async def test_cancel_clears_pending_state():
    context = _context(user_data={"maint_admin_pending": {"device": "xray"}})
    update = _message_update(text="/cancel")

    result = await mae.cancel(update, context)

    assert result == ConversationHandler.END
    assert "maint_admin_pending" not in context.user_data
    update.message.reply_text.assert_awaited_once()


@pytest.mark.asyncio
async def test_handle_timeout_clears_pending_and_notifies():
    bot = FakeBot()
    context = _context(bot=bot, user_data={"maint_admin_pending": {"device": "xray"}})
    update = SimpleNamespace(effective_chat=SimpleNamespace(id=111))

    await mae.handle_timeout(update, context)

    assert "maint_admin_pending" not in context.user_data
    assert bot.sent_messages
    assert bot.sent_messages[0][0] == 111



@pytest.mark.asyncio
async def test_stale_maintenance_status_button_cannot_overwrite_newer_state(temp_equipment_db):
    first_query = FakeQuery("maint_admin_set_enabled:xray:1:0")
    await mae.toggle_enabled(_callback_update(first_query), _context())
    assert await mr.get_enabled_state("xray") == (True, 1)

    # A separate rapid tap from the old menu carries the same expected
    # version but a different callback query ID; it must not toggle back.
    stale_query = FakeQuery("maint_admin_set_enabled:xray:1:0")
    await mae.toggle_enabled(_callback_update(stale_query), _context())

    assert await mr.get_enabled_state("xray") == (True, 1)
    assert "قدیمی" in stale_query.answers[0][0]



@pytest.mark.asyncio
async def test_revoked_admin_cannot_toggle_maintenance(temp_equipment_db, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["999"])
    query = FakeQuery("maint_admin_set_enabled:xray:1:0")

    result = await mae.toggle_enabled(_callback_update(query, user_id=42), _context())

    assert result == ConversationHandler.END
    assert await mr.is_enabled("xray") is False
    assert query.answers[0][1] is True


@pytest.mark.asyncio
async def test_revoked_admin_disables_all_pending_confirmation_keyboards(temp_equipment_db, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["999"])
    bot = SimpleNamespace(edit_message_reply_markup=AsyncMock())
    context = _context(
        bot=bot,
        user_data={
            "maint_admin_pending": {
                "chat_id": 111, "confirmation_chat_id": 111,
                "confirmation_message_id": 501,
            },
            "maint_admin_delete_pending": {
                "chat_id": 111, "message_id": 502,
            },
            "maint_admin_section_delete_pending": {
                "chat_id": 111, "message_id": 503,
            },
        },
    )
    query = FakeQuery("maint_admin_item:xray:common_failures")
    update = _callback_update(query)

    result = await mae.show_item_menu(update, context)

    assert result == ConversationHandler.END
    assert bot.edit_message_reply_markup.await_count == 3
    assert bot.edit_message_reply_markup.await_args_list == [
        call(chat_id=111, message_id=501, reply_markup=None),
        call(chat_id=111, message_id=502, reply_markup=None),
        call(chat_id=111, message_id=503, reply_markup=None),
    ]
    assert not any(key in context.user_data for key in (
        "maint_admin_pending",
        "maint_admin_delete_pending",
        "maint_admin_section_delete_pending",
    ))


@pytest.mark.asyncio
async def test_revoked_admin_cannot_save_pending_maintenance_item(temp_equipment_db, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["999"])
    context = _context(user_data={
        "maint_admin_pending": {
            "device": "xray", "item_key": "common_failures", "content_type": "text",
            "chat_id": 111, "message_id": 555, "operation_id": "pending-op",
        },
    })
    update = _message_update(text="محتوای غیرمجاز")

    result = await mae.receive_text_item(update, context)

    assert result == ConversationHandler.END
    assert await mr.get_items("xray", "common_failures") == []
    assert "maint_admin_pending" not in context.user_data
    assert "دسترسی ادمین" in update.message.reply_text.await_args.args[0]


@pytest.mark.asyncio
async def test_stale_clear_confirmation_does_not_delete_new_items(temp_equipment_db, monkeypatch):
    await mr.add_item("xray", "common_failures", "text", "آیتم اول", None)
    ask_query = FakeQuery("maint_admin_clear_ask:xray:common_failures")
    await mae.ask_clear_confirm(_callback_update(ask_query), _context())
    clear_callback = next(
        data for data in _flatten(ask_query.edited_reply_markup)
        if data.startswith("d:")
    )

    await mr.add_item("xray", "common_failures", "text", "آیتم جدید", None)
    clear_query = FakeQuery(clear_callback)
    result = await mae.do_clear(_callback_update(clear_query), _context())

    assert result == mae.MENU
    assert await mr.get_items("xray", "common_failures") == [
        ("text", "آیتم اول", None), ("text", "آیتم جدید", None),
    ]
    assert clear_query.answers[0][1] is True



@pytest.mark.asyncio
async def test_revoked_admin_cannot_clear_maintenance_section(temp_equipment_db, monkeypatch):
    await mr.add_item("xray", "common_failures", "text", "محتوا", None)
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["999"])
    query = FakeQuery("maint_admin_clear_do:xray:common_failures:1")

    result = await mae.do_clear(_callback_update(query, user_id=42), _context())

    assert result == ConversationHandler.END
    assert await mr.get_items("xray", "common_failures") == [("text", "محتوا", None)]
    assert query.answers and query.answers[0][1] is True



@pytest.mark.asyncio
async def test_revoked_admin_cannot_confirm_item_edit(temp_equipment_db, monkeypatch):
    await mr.add_item("xray", "common_failures", "text", "متن اصلی", None)
    context = _context(user_data={
        "maint_admin_pending": {
            "kind": "edit", "device": "xray", "item_key": "common_failures",
            "item_id": 1, "pending_text": "متن غیرمجاز", "expected_revision": 1,
            "confirmation_token": "valid-token", "operation_id": "edit-op",
        },
    })
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["999"])
    query = FakeQuery("maint_admin_edit_confirm:valid-token")

    result = await mae.confirm_edit_item(_callback_update(query, user_id=42), context)

    assert result == ConversationHandler.END
    assert await mr.get_items("xray", "common_failures") == [("text", "متن اصلی", None)]
    assert "maint_admin_pending" not in context.user_data


@pytest.mark.asyncio
async def test_revoked_admin_cannot_confirm_single_item_delete(temp_equipment_db, monkeypatch):
    await mr.add_item("xray", "common_failures", "text", "محتوای اصلی", None)
    context = _context(user_data={
        "maint_admin_delete_pending": {
            "token": "valid-token", "device": "xray", "item_key": "common_failures",
            "item_id": 1, "expected_revision": 1, "operation_id": "delete-op",
            "message_id": 555,
        },
    })
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["999"])
    query = FakeQuery("maint_admin_delete_confirm:valid-token", message_id=555)

    result = await mae.confirm_delete_item(_callback_update(query, user_id=42), context)

    assert result == ConversationHandler.END
    assert await mr.get_items("xray", "common_failures") == [("text", "محتوای اصلی", None)]
    assert "maint_admin_delete_pending" not in context.user_data


# --- administrator-managed custom sections and media replacement ---

@pytest.mark.asyncio
async def test_admin_can_create_custom_section_with_preview_and_confirmation(temp_equipment_db, monkeypatch):
    monkeypatch.setattr(
        mas, "flush_pending_admin_audits",
        AsyncMock(return_value={"logged": 1, "pending": 0}),
    )
    context = _context()
    start_query = FakeQuery("maint_admin_section_add:xray")
    state = await mae.start_add_section(_callback_update(start_query), context)
    assert state == mae.AWAITING_SECTION_LABEL

    update = _message_update(text="تعمیرات تخصصی")
    state = await mae.receive_section_label(update, context)
    assert state == mae.AWAITING_SECTION_CONFIRM
    token = context.user_data["maint_admin_pending"]["confirmation_token"]

    confirm_query = FakeQuery(f"maint_admin_section_confirm:{token}")
    state = await mae.confirm_section_change(_callback_update(confirm_query), context)

    assert state == mae.MENU
    assert "maint_admin_pending" not in context.user_data
    sections = await mr.get_sections("xray")
    created = [section for section in sections if section["label"] == "تعمیرات تخصصی"]
    assert len(created) == 1
    assert created[0]["is_custom"] is True
    assert "زیربخش ذخیره شد" in (confirm_query.answers[-1][0] or "")


@pytest.mark.asyncio
async def test_admin_menu_exposes_custom_section_name_and_management_actions(temp_equipment_db):
    section_key = await mr.create_section(
        "xray", "بازبینی تخصصی", operation_id="admin-menu-custom-section", admin_id=42,
    )
    menu_query = FakeQuery("maint_admin_open:xray")
    await mae.start_admin_menu(_callback_update(menu_query), _context())

    assert any("بازبینی تخصصی" in text for text in _button_texts(menu_query.edited_reply_markup))
    assert f"mi:xray:{section_key}" in _flatten(menu_query.edited_reply_markup)
    assert f"maint_admin_section_add:xray" in _flatten(menu_query.edited_reply_markup)


@pytest.mark.asyncio
async def test_custom_section_callbacks_stay_within_telegram_limit_for_long_device(temp_equipment_db):
    device = "surgical_instruments"
    section_key = await mr.create_section(
        device, "تعمیرات فوق‌تخصصی",
        operation_id="long-device-custom-section", admin_id=42,
    )
    for index in range(13):
        await mr.add_item(device, section_key, "text", f"آیتم {index}", None)

    _, device_markup = await mae._render_device_menu_text(device)
    _, item_markup = await mae._render_item_menu_text(device, section_key)
    callbacks = _flatten(device_markup) + _flatten(item_markup)

    assert any(value.startswith(f"mi:{device}:{section_key}") for value in callbacks)
    assert any(value.startswith(f"p:{device}:{section_key}:") for value in callbacks)
    assert any(value.startswith(f"a:{device}:{section_key}:") for value in callbacks)
    assert any(value.startswith(f"r:{device}:{section_key}:") for value in callbacks)
    assert any(value.startswith(f"c:{device}:{section_key}") for value in callbacks)
    assert all(1 <= len(value.encode("utf-8")) <= 64 for value in callbacks)

    empty_key = await mr.create_section(
        device, "بخش خالی",
        operation_id="long-device-empty-section", admin_id=42,
    )
    _, empty_markup = await mae._render_item_menu_text(device, empty_key)
    empty_callbacks = _flatten(empty_markup)
    assert any(value.startswith(f"s:{device}:{empty_key}:") for value in empty_callbacks)
    assert all(1 <= len(value.encode("utf-8")) <= 64 for value in empty_callbacks)

    # Exercise the compact callbacks through their handlers, not only the renderer.
    item_query = FakeQuery(f"mi:{device}:{section_key}")
    assert await mae.show_item_menu(_callback_update(item_query), _context()) == mae.MENU

    add_context = _context()
    add_query = FakeQuery(f"a:{device}:{section_key}:t")
    assert await mae.start_add_item(_callback_update(add_query), add_context) == mae.AWAITING_TEXT
    assert add_context.user_data["maint_admin_pending"]["content_type"] == "text"

    clear_query = FakeQuery(f"c:{device}:{section_key}")
    assert await mae.ask_clear_confirm(_callback_update(clear_query), _context()) == mae.MENU
    clear_callbacks = _flatten(clear_query.edited_reply_markup)
    assert f"d:{device}:{section_key}:13" in clear_callbacks
    assert f"n:{device}:{section_key}" in clear_callbacks
    cancel_query = FakeQuery(f"n:{device}:{section_key}")
    assert await mae.cancel_clear(_callback_update(cancel_query), _context()) == mae.MENU

    clear_do = next(value for value in clear_callbacks if value.startswith(f"d:{device}:{section_key}:"))
    do_query = FakeQuery(clear_do)
    assert await mae.do_clear(_callback_update(do_query), _context()) == mae.MENU
    assert await mr.get_items(device, section_key) == []

    rename_query = FakeQuery(f"r:{device}:{empty_key}:1")
    assert await mae.start_rename_section(_callback_update(rename_query), _context()) == mae.AWAITING_SECTION_LABEL

    delete_context = _context()
    delete_query = FakeQuery(f"s:{device}:{empty_key}:1")
    assert await mae.ask_delete_section_confirm(_callback_update(delete_query), delete_context) == mae.AWAITING_SECTION_DELETE_CONFIRM
    delete_callbacks = _flatten(delete_query.edited_reply_markup)
    assert all(1 <= len(value.encode("utf-8")) <= 64 for value in delete_callbacks)
    confirm_callback = next(value for value in delete_callbacks if value.startswith("sdok:"))
    confirm_query = FakeQuery(confirm_callback)
    assert await mae.confirm_delete_section(_callback_update(confirm_query), delete_context) == mae.MENU
    assert await mr.get_section(device, empty_key) is None


@pytest.mark.asyncio
async def test_admin_can_confirm_media_replacement_without_losing_existing_caption(temp_equipment_db, monkeypatch):
    monkeypatch.setattr(
        mam, "flush_pending_admin_audits",
        AsyncMock(return_value={"logged": 1, "pending": 0}),
    )
    await mr.add_item("xray", "common_failures", "photo", "کپشن اصلی", "photo-old")
    item_id, _type, _caption, _file_id, _order, revision = (
        await mr.get_items_with_ids("xray", "common_failures")
    )[0]
    context = _context()
    start_query = FakeQuery(f"maint_admin_replace_media:{item_id}:{revision}")
    state = await mae.start_replace_media(_callback_update(start_query), context)
    assert state == mae.AWAITING_MEDIA

    photo = SimpleNamespace(file_id="photo-new", width=1200, height=800)
    receive_update = _message_update(photo=[photo])
    state = await mae.receive_replacement_photo(receive_update, context)
    assert state == mae.AWAITING_MEDIA_CONFIRM
    token = context.user_data["maint_admin_pending"]["confirmation_token"]

    confirm_query = FakeQuery(f"maint_admin_media_confirm:{token}")
    state = await mae.confirm_replace_media(_callback_update(confirm_query), context)

    snapshot = await mr.get_item_snapshot(item_id)
    assert state == mae.MENU
    assert snapshot[3] == "کپشن اصلی"
    assert snapshot[4] == "photo-new"
    assert snapshot[6] == revision + 1
    assert "✅ فایل رسانه جایگزین شد." in (confirm_query.answers[-1][0] or "")



@pytest.mark.asyncio
async def test_replacement_video_uses_effective_message_when_message_is_none(temp_equipment_db):
    await mr.add_item("xray", "common_failures", "video", "کپشن اصلی", "video-old")
    item_id, _kind, _caption, _file_id, _order, revision = (
        await mr.get_items_with_ids("xray", "common_failures")
    )[0]
    context = _context()
    start_query = FakeQuery(f"maint_admin_replace_media:{item_id}:{revision}")
    assert await mae.start_replace_media(_callback_update(start_query), context) == mae.AWAITING_MEDIA

    update = _message_update(video=SimpleNamespace(file_id="video-new"), caption=None)
    effective_message = update.effective_message
    update.message = None
    effective_message.reply_text.return_value = SimpleNamespace(message_id=890)

    state = await mae.receive_replacement_video(update, context)
    assert state == mae.AWAITING_MEDIA_CONFIRM
    token = context.user_data["maint_admin_pending"]["confirmation_token"]

    confirm_query = FakeQuery(f"maint_admin_media_confirm:{token}", message_id=890)
    assert await mae.confirm_replace_media(_callback_update(confirm_query), context) == mae.MENU

    snapshot = await mr.get_item_snapshot(item_id)
    assert snapshot[3] == "کپشن اصلی"
    assert snapshot[4] == "video-new"
    assert snapshot[6] == revision + 1


@pytest.mark.asyncio
async def test_section_delete_pending_isolated_between_chats(temp_equipment_db):
    context = _context(user_data={
        "maint_admin_section_delete_pending": {
            "chat_id": 222, "message_id": 555, "token": "section-delete-token",
        },
    })
    query = FakeQuery("maint_admin_item:xray:common_failures", chat_id=111)
    update = _callback_update(query)
    update.effective_chat = SimpleNamespace(id=111)

    result = await mae.show_item_menu(update, context)

    assert result == ConversationHandler.END
    assert query.answers[-1][1] is True
    assert context.user_data["maint_admin_section_delete_pending"]["chat_id"] == 222
