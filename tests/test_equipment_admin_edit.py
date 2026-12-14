# tests/test_equipment_admin_edit.py
#
# تست‌های ConversationHandler دکمه‌ی ✏️
# ویرایش ادمین روی اطلاعات دستگاه — اعتبارسنجی، مسیر موفق (شامل هر دو شاخه‌ی
# متن/عکس)، لاگ اقدام ادمین، و timeout.

import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from telegram.error import BadRequest
from telegram.ext import ConversationHandler

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_bot import config, equipment_tree  # noqa: E402
from bme_bot.db import admin_actions_repository, equipment_repository  # noqa: E402
from bme_bot.handlers import equipment_admin_edit, equipment_admin_photo_edit  # noqa: E402
from bme_bot.keyboards import reply_keyboards  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_tree_cache():
    equipment_tree._TREE = None
    yield
    equipment_tree._TREE = None


@pytest.fixture(autouse=True)
def _admin(monkeypatch):
    # Handler tests use user 42 by default; keep the default identity authorized.
    # Individual negative-permission tests override this value in their test body.
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["42"])


@pytest.fixture
def temp_equipment_db(tmp_path, monkeypatch):
    db_path = tmp_path / "medical_device_test.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """CREATE TABLE information (
            name TEXT PRIMARY KEY, definition TEXT, photo TEXT, types TEXT, structure TEXT,
            operation TEXT, related_technologies TEXT, advantages_disadvantages TEXT, safety TEXT
        )"""
    )
    conn.execute(
        "INSERT INTO information VALUES (?,?,?,?,?,?,?,?,?)",
        ("xray", "تعریف اشعه ایکس", "PHOTO123", "انواع", "ساختار قدیمی", "عملکرد", "تک مشابه", "مزایا", "ایمنی"),
    )
    conn.commit()
    conn.close()
    monkeypatch.setattr(config, "EQUIPMENT_DB_PATH", str(db_path))
    return db_path


class FakeQuery:
    def __init__(self, data, chat_id=111, message_id=555, photo=None):
        self.data = data
        self.answers = []
        self.edited_texts = []
        self.edited_captions = []
        self.message = SimpleNamespace(chat_id=chat_id, message_id=message_id, photo=photo)

    async def answer(self, text=None, show_alert=False):
        self.answers.append((text, show_alert))

    async def edit_message_text(self, text, **kwargs):
        self.edited_texts.append(text)

    async def edit_message_caption(self, caption, **kwargs):
        self.edited_captions.append((self.message.chat_id, self.message.message_id, caption, kwargs.get("reply_markup")))

    async def edit_message_reply_markup(self, reply_markup=None):
        self.edited_reply_markup = reply_markup


class FakeBot:
    def __init__(self, fail_edit=False, rich_side_effect=None):
        """rich_side_effect: اگه Exception باشه، هر صدازدن do_api_request
        (هم sendRichMessage پیش‌نمایش، هم editMessageText+rich_message
        زنده‌سازی بعد از تایید) همونو raise می‌کنه — پیش‌فرض None یعنی
        موفق. fail_edit فقط رو edit_message_text/edit_message_caption
        legacy تاثیر می‌ذاره — عمداً مستقل از rich_side_effect، چون این دو
        مسیر (Rich و legacy) کاملاً جدان و تست‌هایی که می‌خوان فقط legacy
        رو فیل کنن نباید ناخواسته پیش‌نمایش Rich رو هم خراب کنن."""
        self.fail_edit = fail_edit
        self.sent_messages = []
        self.sent_photos = []
        self.deleted_messages = []
        self.edited_texts = []
        self.edited_captions = []
        self.rich_calls: list[tuple[str, dict]] = []
        self._rich_side_effect = rich_side_effect

        async def _do_api_request(method, payload):
            self.rich_calls.append((method, payload))
            if isinstance(self._rich_side_effect, Exception):
                raise self._rich_side_effect
            return {"ok": True}

        self.do_api_request = AsyncMock(side_effect=_do_api_request)

    async def send_message(self, chat_id, text, **kwargs):
        self.sent_messages.append((chat_id, text))

    async def send_photo(self, chat_id, photo, caption=None, **kwargs):
        self.sent_photos.append((chat_id, photo, caption, kwargs.get("reply_markup")))

    async def get_file(self, file_id):
        self.requested_files = getattr(self, "requested_files", [])
        self.requested_files.append(file_id)

        class FakeTelegramFile:
            async def download_as_bytearray(self):
                return bytearray(b"\xff\xd8\xfftest-image")

        return FakeTelegramFile()

    async def edit_message_reply_markup(self, chat_id, message_id, reply_markup=None):
        self.edited_reply_markups = getattr(self, "edited_reply_markups", [])
        self.edited_reply_markups.append((chat_id, message_id, reply_markup))

    async def delete_message(self, chat_id, message_id):
        self.deleted_messages.append((chat_id, message_id))

    async def edit_message_text(self, chat_id, message_id, text, reply_markup=None):
        if self.fail_edit:
            raise RuntimeError("simulated: message too old to edit")
        self.edited_texts.append((chat_id, message_id, text, reply_markup))

    async def edit_message_caption(self, chat_id, message_id, caption, reply_markup=None, parse_mode=None):
        if self.fail_edit:
            raise RuntimeError("simulated: message too old to edit")
        self.edited_captions.append((chat_id, message_id, caption, reply_markup))


def _make_callback_update(query, user_id=42):
    return SimpleNamespace(callback_query=query, effective_user=SimpleNamespace(id=user_id))


def _make_message_update(text, user_id=42, chat_id=111, entities=None):
    message = SimpleNamespace(text=text, entities=entities or [], reply_text=AsyncMock())
    return SimpleNamespace(message=message, effective_user=SimpleNamespace(id=user_id), effective_chat=SimpleNamespace(id=chat_id))


def _make_context(bot=None, user_data=None):
    return SimpleNamespace(bot=bot or FakeBot(), user_data=user_data if user_data is not None else {})


# --- start_edit: اعتبارسنجی ---

@pytest.mark.asyncio
async def test_non_admin_cannot_start_edit(temp_equipment_db, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["999"])  # ۴۲ ادمین نیست
    query = FakeQuery("admin_edit_field:xray:structure:imaging_devices")
    update = _make_callback_update(query, user_id=42)
    context = _make_context()

    result = await equipment_admin_edit.start_edit(update, context)

    assert result == ConversationHandler.END
    assert query.answers and query.answers[0][1] is True  # show_alert
    assert "equipment_edit" not in context.user_data


@pytest.mark.asyncio
async def test_malformed_callback_data_is_rejected(temp_equipment_db, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["42"])
    query = FakeQuery("admin_edit_field:xray")  # فقط ۲ تکه؛ فرمت جدید ۳ تکه است
    update = _make_callback_update(query)
    context = _make_context()

    result = await equipment_admin_edit.start_edit(update, context)

    assert result == ConversationHandler.END
    assert query.answers and "نامعتبر" in query.answers[0][0]


@pytest.mark.asyncio
async def test_fabricated_device_is_rejected(temp_equipment_db, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["42"])
    query = FakeQuery("admin_edit_field:fake_device:structure:imaging_devices")
    update = _make_callback_update(query)
    context = _make_context()

    result = await equipment_admin_edit.start_edit(update, context)

    assert result == ConversationHandler.END
    assert "equipment_edit" not in context.user_data
    assert query.answers and "نامعتبر" in query.answers[0][0]


@pytest.mark.asyncio
async def test_unlisted_action_is_rejected(temp_equipment_db, monkeypatch):
    """همان allow-list که equipment_repository برای SQL امن‌سازی استفاده
    می‌کند، اینجا هم قبل از شروع مکالمه چک می‌شود."""
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["42"])
    query = FakeQuery("admin_edit_field:xray:secret_column:imaging_devices")
    update = _make_callback_update(query)
    context = _make_context()

    result = await equipment_admin_edit.start_edit(update, context)

    assert result == ConversationHandler.END
    assert "equipment_edit" not in context.user_data
    assert query.answers and "نامعتبر" in query.answers[0][0]


@pytest.mark.asyncio
async def test_new_format_callback_reads_line_from_tree(temp_equipment_db, monkeypatch):
    """فرمت جدید (بدون line) باید کار کند و line را از device_line بخواند."""
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["42"])
    query = FakeQuery("admin_edit_field:xray:structure", chat_id=111, message_id=555)
    update = _make_callback_update(query)
    context = _make_context(bot=FakeBot())

    result = await equipment_admin_edit.start_edit(update, context)

    assert result == equipment_admin_edit.AWAITING_NEW_TEXT
    state = context.user_data["equipment_edit"]
    assert (state["device"], state["action"], state["line"]) == ("xray", "structure", "imaging_devices")


@pytest.mark.asyncio
async def test_valid_edit_request_prompts_and_stores_state(temp_equipment_db, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["42"])
    query = FakeQuery("admin_edit_field:xray:structure:imaging_devices", chat_id=111, message_id=555)
    bot = FakeBot()
    update = _make_callback_update(query)
    context = _make_context(bot=bot)

    result = await equipment_admin_edit.start_edit(update, context)

    assert result == equipment_admin_edit.AWAITING_NEW_TEXT
    assert context.user_data["equipment_edit"] == {
        "device": "xray", "action": "structure", "line": "imaging_devices",
        "chat_id": 111, "message_id": 555,
        "original_text": "ساختار قدیمی", "check_expected_text": True, "message_has_photo": False,
    }
    assert bot.sent_messages
    assert "ساختار قدیمی" in bot.sent_messages[0][1]


@pytest.mark.asyncio
async def test_receive_new_text_rejects_invalid_markdown_without_saving(temp_equipment_db, monkeypatch):
    """رگرسیون: اگه متن ادمین فرمت Rich Markdown معتبری نداشته باشه (مثلاً
    یه `**` بدون جفت)، equipment_callbacks بعداً با Rich Markdown می‌خواد
    نشونش بده و شکست می‌خوره — چیزی که قبلاً هیچ‌جا چک نمی‌شد و کل بخش رو
    برای همه‌ی کاربران خراب می‌کرد. الان باید همون‌جا (با یه صدازدن واقعی
    sendRichMessage برای پیش‌نمایش) رد بشه، هیچی هم ذخیره نشه."""
    log_action_mock = AsyncMock()
    monkeypatch.setattr(admin_actions_repository, "log_action", log_action_mock)
    bot = FakeBot(rich_side_effect=BadRequest("Can't parse entities"))
    context = _make_context(bot=bot, user_data={
        "equipment_edit": {"device": "xray", "action": "structure", "line": "imaging_devices",
                            "chat_id": 111, "message_id": 555},
    })
    update = _make_message_update("متن با ** ستاره‌ی جفت‌نشده")

    result = await equipment_admin_edit.receive_new_text(update, context)

    assert result == equipment_admin_edit.AWAITING_NEW_TEXT
    stored = await equipment_repository.get_action_text("xray", "structure")
    assert stored != "متن با ** ستاره‌ی جفت‌نشده"
    log_action_mock.assert_not_called()
    assert not bot.edited_texts
    assert bot.do_api_request.await_count == 1  # پیش‌نمایش، که شکست خورد
    update.message.reply_text.assert_awaited_once()  # پیام توضیح خطا برای ادمین


# --- ویرایش تصویر معرفی دستگاه ---


@pytest.mark.asyncio
async def test_non_admin_cannot_start_photo_edit(temp_equipment_db, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["999"])
    query = FakeQuery("admin_edit_photo:xray")
    context = _make_context()

    result = await equipment_admin_edit.start_photo_edit(_make_callback_update(query), context)

    assert result == ConversationHandler.END
    assert query.answers and query.answers[0][1] is True
    assert "equipment_edit" not in context.user_data


@pytest.mark.asyncio
async def test_start_photo_edit_prompts_admin_and_keeps_text_state(temp_equipment_db, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["42"])
    query = FakeQuery("admin_edit_photo:xray", chat_id=111, message_id=555)
    bot = FakeBot()
    context = _make_context(bot=bot)

    result = await equipment_admin_edit.start_photo_edit(_make_callback_update(query), context)

    assert result == equipment_admin_edit.AWAITING_NEW_PHOTO
    state = context.user_data["equipment_edit"]
    assert state["device"] == "xray"
    assert state["action"] == "definition"
    assert state["edit_mode"] == "photo"
    assert (state["chat_id"], state["message_id"]) == (111, 555)
    assert "متن معرفی فعلی حفظ می‌شود" in bot.sent_messages[0][1]


@pytest.mark.asyncio
async def test_receive_new_photo_ignores_upload_from_another_chat():
    edit_state = {
        "device": "xray",
        "action": "definition",
        "chat_id": 222,
        "message_id": 555,
        "edit_mode": "photo",
    }
    context = _make_context(user_data={"equipment_edit": edit_state})
    message = SimpleNamespace(photo=[], reply_text=AsyncMock())
    update = SimpleNamespace(
        message=message,
        effective_chat=SimpleNamespace(id=111),
        effective_user=SimpleNamespace(id=42),
    )

    result = await equipment_admin_edit.receive_new_photo(update, context)

    assert result == ConversationHandler.END
    assert context.user_data["equipment_edit"] == edit_state
    message.reply_text.assert_awaited_once()
    assert "گفت‌وگوی دیگری" in message.reply_text.await_args.args[0]


@pytest.mark.asyncio
async def test_receive_new_photo_previews_largest_size_without_saving(temp_equipment_db, monkeypatch):
    monkeypatch.setattr(equipment_admin_photo_edit, "normalize_equipment_photo", lambda data: data)
    bot = FakeBot()
    context = _make_context(bot=bot, user_data={
        "equipment_edit": {
            "device": "xray", "action": "definition", "line": "imaging_devices",
            "chat_id": 111, "message_id": 555, "edit_mode": "photo",
        },
    })
    photos = [
        SimpleNamespace(file_id="SMALL_ID", width=90, height=90, file_size=1000),
        SimpleNamespace(file_id="LARGE_ID", width=800, height=800, file_size=40000),
    ]
    message = SimpleNamespace(photo=photos, reply_text=AsyncMock())
    update = SimpleNamespace(
        message=message, effective_chat=SimpleNamespace(id=111),
        effective_user=SimpleNamespace(id=42), update_id=987,
    )

    result = await equipment_admin_edit.receive_new_photo(update, context)

    assert result == equipment_admin_edit.AWAITING_PHOTO_CONFIRMATION
    assert bot.sent_photos[0][1] == b"\xff\xd8\xfftest-image"
    assert context.user_data["equipment_edit"]["pending_photo_data"] == b"\xff\xd8\xfftest-image"
    assert bot.requested_files == ["LARGE_ID"]
    assert await equipment_repository.get_definition_with_photo("xray") == ("تعریف اشعه ایکس", "PHOTO123")


@pytest.mark.asyncio
async def test_failed_replacement_preview_keeps_previous_preview_confirmable(temp_equipment_db, monkeypatch):
    monkeypatch.setattr(equipment_admin_photo_edit, "normalize_equipment_photo", lambda data: data)
    old_photo = b"\xff\xd8\xffold-image"
    bot = FakeBot()
    context = _make_context(bot=bot, user_data={
        "equipment_edit": {
            "device": "xray", "action": "definition", "line": "imaging_devices",
            "chat_id": 111, "message_id": 555, "edit_mode": "photo",
            "preview_message_id": 777, "pending_photo_data": old_photo,
            "operation_id": "old-operation",
        },
    })
    monkeypatch.setattr(
        equipment_admin_photo_edit,
        "call_telegram_once",
        AsyncMock(return_value=SimpleNamespace(
            status=equipment_admin_photo_edit.DeliveryStatus.REJECTED,
            error_type="PreviewRejected",
        )),
    )
    message = SimpleNamespace(
        photo=[SimpleNamespace(file_id="NEW_FILE_ID", width=700, height=700, file_size=50000)],
        reply_text=AsyncMock(),
    )
    update = SimpleNamespace(
        message=message, effective_chat=SimpleNamespace(id=111),
        effective_user=SimpleNamespace(id=42), update_id=988,
    )

    result = await equipment_admin_edit.receive_new_photo(update, context)

    state = context.user_data["equipment_edit"]
    assert result == equipment_admin_edit.AWAITING_PHOTO_CONFIRMATION
    assert state["preview_message_id"] == 777
    assert state["pending_photo_data"] == old_photo
    assert state["operation_id"] == "old-operation"
    message.reply_text.assert_awaited_once()


@pytest.mark.asyncio
async def test_confirm_photo_edit_updates_photo_and_preserves_definition(temp_equipment_db, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["42"])
    monkeypatch.setattr(equipment_admin_photo_edit, "flush_pending_admin_audits", AsyncMock(return_value={"logged": 1, "pending": 0}))
    bot = FakeBot()
    query = FakeQuery("equipment_photo_confirm", chat_id=111, message_id=777)
    context = _make_context(bot=bot, user_data={
        "equipment_edit": {
            "device": "xray", "action": "definition", "line": "imaging_devices",
            "chat_id": 111, "message_id": 555, "edit_mode": "photo",
            "pending_photo_data": b"\xff\xd8\xfftest-image", "operation_id": "photo-op",
        },
    })

    result = await equipment_admin_edit.confirm_photo_edit(_make_callback_update(query), context)

    assert result == ConversationHandler.END
    assert await equipment_repository.get_action_text("xray", "definition") == "تعریف اشعه ایکس"
    assert (await equipment_repository.get_definition_with_photo("xray"))[1] == b"\xff\xd8\xfftest-image"
    assert query.edited_captions[0][2] == "تعریف اشعه ایکس"
    assert "equipment_edit" not in context.user_data
    assert bot.deleted_messages == [(111, 555)]


@pytest.mark.asyncio
async def test_cancel_command_disables_pending_photo_preview_keyboard():
    bot = FakeBot()
    context = _make_context(bot=bot, user_data={
        "equipment_edit": {
            "device": "xray", "edit_mode": "photo",
            "chat_id": 111, "message_id": 555, "preview_message_id": 777,
        },
    })
    update = _make_message_update("/cancel")

    result = await equipment_admin_edit.cancel_edit(update, context)

    assert result == ConversationHandler.END
    assert "equipment_edit" not in context.user_data
    assert bot.edited_reply_markups == [(111, 777, None)]


@pytest.mark.asyncio
async def test_cancel_photo_edit_confirmation_clears_state_without_saving(temp_equipment_db):
    query = FakeQuery("equipment_photo_cancel", chat_id=111, message_id=777)
    context = _make_context(user_data={
        "equipment_edit": {
            "device": "xray", "action": "definition", "line": "imaging_devices",
            "chat_id": 111, "message_id": 555, "edit_mode": "photo",
            "pending_photo_data": b"\xff\xd8\xffunsaved",
        },
    })

    result = await equipment_admin_edit.cancel_photo_edit_confirmation(_make_callback_update(query), context)

    assert result == ConversationHandler.END
    assert "equipment_edit" not in context.user_data
    assert (await equipment_repository.get_definition_with_photo("xray"))[1] == "PHOTO123"
    assert query.edited_captions[0][2] == "ویرایش تصویر لغو شد."


@pytest.mark.asyncio
async def test_photo_entrypoint_and_photo_states_are_registered():
    entrypoint_patterns = [
        handler.pattern.pattern for handler in equipment_admin_edit.equipment_edit_conversation.entry_points
        if hasattr(handler, "pattern")
    ]
    assert any(pattern == r"^admin_edit_photo:" for pattern in entrypoint_patterns)
    states = equipment_admin_edit.equipment_edit_conversation.states
    assert equipment_admin_edit.AWAITING_NEW_PHOTO in states
    assert equipment_admin_edit.AWAITING_PHOTO_CONFIRMATION in states


# --- receive_new_text: مسیر موفق ---

@pytest.mark.asyncio
async def test_receive_new_text_shows_preview_and_awaits_confirmation_without_saving(temp_equipment_db, monkeypatch):
    """رگرسیون UX: قبلاً همین‌جا (بعد از پیش‌نمایش موفق) مستقیم ذخیره
    می‌شد. الان باید فقط پیش‌نمایش با دکمه‌ی تایید/لغو نشون بده و منتظر
    بمونه — هیچی نباید تا قبل از تپ ✅ به دیتابیس نوشته بشه."""
    log_action_mock = AsyncMock()
    monkeypatch.setattr(admin_actions_repository, "log_action", log_action_mock)
    bot = FakeBot()
    context = _make_context(bot=bot, user_data={
        "equipment_edit": {"device": "xray", "action": "structure", "line": "imaging_devices",
                            "chat_id": 111, "message_id": 555},
    })
    update = _make_message_update("ساختار تازه و به‌روز")

    result = await equipment_admin_edit.receive_new_text(update, context)

    assert result == equipment_admin_edit.AWAITING_CONFIRMATION
    # هنوز چیزی ذخیره نشده — مقدار قدیمی دست‌نخورده مونده
    stored = await equipment_repository.get_action_text("xray", "structure")
    assert stored == "ساختار قدیمی"
    log_action_mock.assert_not_called()
    assert not bot.edited_texts
    assert context.user_data["equipment_edit"]["pending_text"] == "ساختار تازه و به‌روز"

    # پیش‌نمایش خودش از طریق sendRichMessage خام رفته (نه reply_text)
    assert bot.do_api_request.await_count == 1
    rich_method, rich_payload = bot.rich_calls[0]
    assert rich_method == "sendRichMessage"
    assert "ساختار تازه و به‌روز" in rich_payload["rich_message"]["markdown"]

    # دکمه‌های تایید/لغو در یه پیام جدای reply_text ارسال شدن
    update.message.reply_text.assert_awaited_once()
    sent_kwargs = update.message.reply_text.await_args.kwargs
    markup = sent_kwargs.get("reply_markup")
    labels = [btn.text for row in markup.inline_keyboard for btn in row]
    assert "✅ تایید و جایگزینی" in labels
    assert "❌ لغو" in labels


@pytest.mark.asyncio
async def test_receive_new_text_for_definition_does_not_touch_caption_before_confirmation(temp_equipment_db, monkeypatch):
    """پوشش مسیر عکس در مرحله‌ی پیش‌نمایش: چون چیزی هنوز ذخیره/زنده‌سازی
    نشده، edit_message_caption هم نباید در این مرحله صدا زده بشه —
    رجوع به test_confirm_edit_for_definition_edits_caption_not_text برای
    مرحله‌ی واقعیِ بعد از تایید."""
    monkeypatch.setattr(admin_actions_repository, "log_action", AsyncMock())
    bot = FakeBot()
    context = _make_context(bot=bot, user_data={
        "equipment_edit": {"device": "xray", "action": "definition", "line": "imaging_devices",
                            "chat_id": 111, "message_id": 555, "message_has_photo": True},
    })
    update = _make_message_update("تعریف تازه")

    result = await equipment_admin_edit.receive_new_text(update, context)

    assert result == equipment_admin_edit.AWAITING_CONFIRMATION
    assert not bot.edited_texts
    assert not bot.edited_captions




@pytest.mark.asyncio
async def test_definition_without_photo_uses_rich_message_and_accepts_long_text(temp_equipment_db, monkeypatch):
    monkeypatch.setattr(admin_actions_repository, "log_action", AsyncMock())
    context = _make_context(bot=FakeBot(), user_data={
        "equipment_edit": {"device": "xray", "action": "definition", "line": "imaging_devices",
                           "chat_id": 111, "message_id": 555, "message_has_photo": False},
    })
    long_text = "تعریف " * 250
    update = _make_message_update(long_text)

    result = await equipment_admin_edit.receive_new_text(update, context)

    assert result == equipment_admin_edit.AWAITING_CONFIRMATION
    assert context.user_data["equipment_edit"]["pending_text"] == long_text
    assert context.user_data["equipment_edit"]["pending_text"].startswith("تعریف")
    assert context.bot.rich_calls[0][0] == "sendRichMessage"
    assert context.bot.rich_calls[0][1]["rich_message"]["markdown"].endswith(long_text)
    assert update.message.reply_text.await_count == 1


@pytest.mark.asyncio
async def test_definition_without_photo_rejects_invalid_rich_markdown(temp_equipment_db, monkeypatch):
    bot = FakeBot(rich_side_effect=BadRequest("Can't parse Rich Markdown"))
    context = _make_context(bot=bot, user_data={
        "equipment_edit": {
            "device": "xray", "action": "definition", "line": "imaging_devices",
            "chat_id": 111, "message_id": 555, "message_has_photo": False,
        },
    })
    update = _make_message_update("تعریف با ** ستاره ناقص")

    result = await equipment_admin_edit.receive_new_text(update, context)

    assert result == equipment_admin_edit.AWAITING_NEW_TEXT
    assert "pending_text" not in context.user_data["equipment_edit"]
    assert bot.do_api_request.await_count == 1
    update.message.reply_text.assert_awaited_once()

@pytest.mark.asyncio
async def test_receive_new_text_rejects_definition_over_limit_in_utf16_units_even_if_under_in_python_len(
    temp_equipment_db, monkeypatch,
):
    """۱۰۲۰ کاراکتر فارسی (۱ واحد UTF-16 هرکدام) + ۳ تا 👤 (۲ واحد UTF-16
    هرکدام، خارج از BMP) = len() پایتون ۱۰۲۳ (زیر سقف ۱۰۲۴!) ولی UTF-16
    واقعی ۱۰۲۶ (بالای سقف). اگه چک با len() خام انجام می‌شد (باگی که
    همین تست جلوش رو می‌گیره)، این متن اشتباهاً قبول می‌شد."""
    monkeypatch.setattr(admin_actions_repository, "log_action", AsyncMock())
    bot = FakeBot()
    text_with_emoji = "ا" * 1020 + "👤" * 3
    assert len(text_with_emoji) == 1023  # زیر سقف از نظر len() خام پایتون
    context = _make_context(bot=bot, user_data={
        "equipment_edit": {"device": "xray", "action": "definition", "line": "imaging_devices",
                            "chat_id": 111, "message_id": 555, "message_has_photo": True},
    })
    update = _make_message_update(text_with_emoji)

    result = await equipment_admin_edit.receive_new_text(update, context)

    assert result == equipment_admin_edit.AWAITING_NEW_TEXT
    stored = await equipment_repository.get_action_text("xray", "definition")
    assert stored != text_with_emoji


@pytest.mark.asyncio
async def test_receive_new_text_rejects_oversized_definition(temp_equipment_db, monkeypatch):
    """definition به‌شکل کپشن عکس نمایش داده می‌شود (سقف تلگرام ۱۰۲۴ کاراکتر)
    — یه متن طولانی‌تر باید رد بشه، نه این‌که «موفق» ذخیره بشه و بعداً همه‌ی
    کاربران رو خراب کنه."""
    monkeypatch.setattr(admin_actions_repository, "log_action", AsyncMock())
    bot = FakeBot()
    oversized_text = "الف" * 1025
    context = _make_context(bot=bot, user_data={
        "equipment_edit": {"device": "xray", "action": "definition", "line": "imaging_devices",
                            "chat_id": 111, "message_id": 555, "message_has_photo": True},
    })
    update = _make_message_update(oversized_text)

    result = await equipment_admin_edit.receive_new_text(update, context)

    assert result == equipment_admin_edit.AWAITING_NEW_TEXT
    stored = await equipment_repository.get_action_text("xray", "definition")
    assert stored != oversized_text  # چیزی ذخیره نشده
    assert not bot.edited_captions
    admin_actions_repository.log_action.assert_not_called()
    warning_text = update.message.reply_text.await_args.args[0]
    assert "1024" in warning_text


@pytest.mark.asyncio
async def test_receive_new_text_allows_oversized_text_for_non_definition_action(temp_equipment_db, monkeypatch):
    """محدودیت فقط مخصوص definition است — بقیه‌ی اکشن‌ها با edit_message_text
    نمایش داده می‌شوند (سقف ۴۰۹۶)، پس نباید به این سقف ۱۰۲۴ محدود بشن."""
    monkeypatch.setattr(admin_actions_repository, "log_action", AsyncMock())
    bot = FakeBot()
    long_but_allowed_text = "ب" * 1500
    context = _make_context(bot=bot, user_data={
        "equipment_edit": {"device": "xray", "action": "structure", "line": "imaging_devices",
                            "chat_id": 111, "message_id": 555},
    })
    update = _make_message_update(long_but_allowed_text)

    result = await equipment_admin_edit.receive_new_text(update, context)

    assert result == equipment_admin_edit.AWAITING_CONFIRMATION
    # هنوز ذخیره نشده، فقط منتظر تاییده — همون متن تو pending_text نشسته
    assert context.user_data["equipment_edit"]["pending_text"] == long_but_allowed_text
    stored = await equipment_repository.get_action_text("xray", "structure")
    assert stored != long_but_allowed_text


@pytest.mark.asyncio
async def test_receive_new_text_preview_step_never_touches_original_message(temp_equipment_db, monkeypatch):
    """مرحله‌ی پیش‌نمایش نباید اصلاً سعی کنه پیام اصلی رو زنده‌سازی کنه —
    این کار فقط بعد از تایید صریح (confirm_edit) انجام می‌شه؛ رجوع به
    test_confirm_edit_still_succeeds_if_original_message_refresh_fails
    برای رفتار واقعیِ «شکست زنده‌سازی نباید کل عملیات رو خراب کنه»."""
    monkeypatch.setattr(admin_actions_repository, "log_action", AsyncMock())
    bot = FakeBot(fail_edit=True)
    context = _make_context(bot=bot, user_data={
        "equipment_edit": {"device": "xray", "action": "structure", "line": "imaging_devices",
                            "chat_id": 111, "message_id": 555},
    })
    update = _make_message_update("ساختار تازه")

    result = await equipment_admin_edit.receive_new_text(update, context)

    assert result == equipment_admin_edit.AWAITING_CONFIRMATION
    assert not bot.edited_texts  # bot.fail_edit=True هم فرقی نمی‌کنه، چون اصلاً صدا زده نمی‌شه
    update.message.reply_text.assert_awaited_once()  # تاییدیه همچنان رفته


@pytest.mark.asyncio
async def test_receive_new_text_ignores_messages_from_another_chat():
    edit_state = {
        "device": "xray",
        "action": "structure",
        "chat_id": 222,
        "message_id": 555,
    }
    context = _make_context(user_data={"equipment_edit": edit_state})
    update = _make_message_update("متن جدید", chat_id=111)

    result = await equipment_admin_edit.receive_new_text(update, context)

    assert result == ConversationHandler.END
    assert context.user_data["equipment_edit"] == edit_state
    update.message.reply_text.assert_awaited_once()


@pytest.mark.asyncio
async def test_receive_new_text_without_state_shows_internal_error(temp_equipment_db):
    """محافظ دفاعی: اگر state گم شده باشد (نباید عملاً پیش بیاید)."""
    context = _make_context(user_data={})
    update = _make_message_update("یک متنی")

    result = await equipment_admin_edit.receive_new_text(update, context)

    assert result == ConversationHandler.END
    update.message.reply_text.assert_awaited_once()


# --- cancel + timeout ---

@pytest.mark.asyncio
async def test_cancel_edit_clears_state():
    context = _make_context(user_data={"equipment_edit": {"device": "xray"}})
    update = _make_message_update("/cancel")

    result = await equipment_admin_edit.cancel_edit(update, context)

    assert result == ConversationHandler.END
    assert "equipment_edit" not in context.user_data
    update.message.reply_text.assert_awaited_once()


# --- confirm_edit / cancel_edit_confirmation: تنها جایی که واقعاً می‌نویسه ---

@pytest.mark.asyncio
async def test_confirm_edit_saves_logs_and_refreshes_original_message(temp_equipment_db, monkeypatch):
    log_action_mock = AsyncMock()
    monkeypatch.setattr(admin_actions_repository, "log_action", log_action_mock)
    bot = FakeBot()
    query = FakeQuery("equipment_edit_confirm:latest-token", chat_id=111, message_id=555)
    context = _make_context(bot=bot, user_data={
        "equipment_edit": {"device": "xray", "action": "structure", "line": "imaging_devices",
                            "chat_id": 111, "message_id": 555, "pending_text": "ساختار تازه و به‌روز",
                            "confirmation_token": "latest-token", "confirmation_message_id": 555},
    })
    update = _make_callback_update(query)

    result = await equipment_admin_edit.confirm_edit(update, context)

    assert result == ConversationHandler.END
    stored = await equipment_repository.get_action_text("xray", "structure")
    assert stored == "ساختار تازه و به‌روز"
    log_action_mock.assert_awaited_once()
    assert log_action_mock.await_args.args == (42, "edit_equipment_field")
    assert log_action_mock.await_args.kwargs["target"] == "xray:structure"
    assert log_action_mock.await_args.kwargs["operation_id"]
    assert "equipment_edit" not in context.user_data
    assert query.answers == [(None, False)]
    assert query.edited_texts == ["✅ ذخیره شد."]
    # پیام اصلی (همانی که ادمین رویش ✏️ زده بود) هم باید زنده‌سازی شده باشد —
    # از طریق Rich (editMessageText+rich_message)، نه legacy، چون لایه‌ی اول
    # موفق می‌شه (bot.rich_calls پر می‌شه، bot.edited_texts خالی می‌مونه چون
    # اصلاً به fallback نیاز نبوده).
    assert not bot.edited_texts
    rich_method, rich_payload = bot.rich_calls[0]
    assert rich_method == "editMessageText"
    assert rich_payload["chat_id"] == 111
    assert rich_payload["message_id"] == 555
    assert rich_payload["rich_message"]["markdown"] == "ساختار تازه و به‌روز"


@pytest.mark.asyncio
async def test_equipment_confirmation_from_another_chat_cannot_commit(temp_equipment_db):
    query = FakeQuery("equipment_edit_confirm:current-token", chat_id=111, message_id=555)
    context = _make_context(user_data={
        "equipment_edit": {
            "device": "xray", "action": "structure", "line": "imaging_devices",
            "chat_id": 222, "message_id": 555,
            "original_text": "ساختار قدیمی", "check_expected_text": True,
            "pending_text": "ساختار مخرب", "confirmation_token": "current-token",
            "confirmation_message_id": 555,
        },
    })

    result = await equipment_admin_edit.confirm_edit(_make_callback_update(query), context)

    assert result == equipment_admin_edit.AWAITING_CONFIRMATION
    assert query.answers[-1][1] is True
    assert context.user_data["equipment_edit"]["chat_id"] == 222
    assert await equipment_repository.get_action_text("xray", "structure") == "ساختار قدیمی"


@pytest.mark.asyncio
async def test_cancel_in_another_chat_does_not_clear_equipment_edit():
    context = _make_context(user_data={
        "equipment_edit": {"device": "xray", "action": "structure", "chat_id": 222},
    })
    update = _make_message_update("/cancel", chat_id=111)

    result = await equipment_admin_edit.cancel_edit(update, context)

    assert result == ConversationHandler.END
    assert context.user_data["equipment_edit"]["chat_id"] == 222
    update.message.reply_text.assert_awaited_once()
    assert "گفت‌وگوی دیگری" in update.message.reply_text.await_args.args[0]


@pytest.mark.asyncio
async def test_confirm_edit_for_definition_edits_caption_not_text(temp_equipment_db, monkeypatch):
    """پوشش مسیر عکس الزامی بود: definition باید edit_message_caption صدا
    بزند، نه edit_message_text (که روی پیام‌های عکس‌دار خطا می‌دهد)."""
    monkeypatch.setattr(admin_actions_repository, "log_action", AsyncMock())
    bot = FakeBot()
    query = FakeQuery("equipment_edit_confirm:latest-token", chat_id=111, message_id=555)
    context = _make_context(bot=bot, user_data={
        "equipment_edit": {"device": "xray", "action": "definition", "line": "imaging_devices",
                            "chat_id": 111, "message_id": 555, "pending_text": "تعریف تازه",
                            "confirmation_token": "latest-token", "confirmation_message_id": 555, "message_has_photo": True},
    })
    update = _make_callback_update(query)

    await equipment_admin_edit.confirm_edit(update, context)

    assert not bot.edited_texts
    assert bot.edited_captions
    chat_id, message_id, caption, _ = bot.edited_captions[0]
    assert (chat_id, message_id, caption) == (111, 555, "تعریف تازه")


@pytest.mark.asyncio
async def test_confirm_edit_still_succeeds_if_original_message_refresh_fails(temp_equipment_db, monkeypatch):
    """اگر پیام اصلی خیلی قدیمی/غیرقابل‌ویرایش باشد (هم لایه‌ی Rich هم
    fallback قدیمی هر دو شکست بخورند)، ذخیره‌سازی همچنان باید موفق بماند —
    فقط منظره‌ی زنده‌سازی نمی‌شود، کل عملیات نباید شکست بخورد."""
    monkeypatch.setattr(admin_actions_repository, "log_action", AsyncMock())
    bot = FakeBot(fail_edit=True, rich_side_effect=RuntimeError("simulated: too old to edit"))
    query = FakeQuery("equipment_edit_confirm:latest-token", chat_id=111, message_id=555)
    context = _make_context(bot=bot, user_data={
        "equipment_edit": {"device": "xray", "action": "structure", "line": "imaging_devices",
                            "chat_id": 111, "message_id": 555, "pending_text": "ساختار تازه",
                            "confirmation_token": "latest-token", "confirmation_message_id": 555},
    })
    update = _make_callback_update(query)

    result = await equipment_admin_edit.confirm_edit(update, context)

    assert result == ConversationHandler.END
    stored = await equipment_repository.get_action_text("xray", "structure")
    assert stored == "ساختار تازه"
    assert query.edited_texts == ["✅ ذخیره شد."]  # پیام تاییدیه هرحال رفته
    assert not bot.edited_texts  # fallback legacy هم امتحان شد، ولی اونم شکست خورد (fail_edit=True)


@pytest.mark.asyncio
async def test_confirm_edit_rejects_stale_preview_when_another_admin_changed_text(temp_equipment_db, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["42"])
    monkeypatch.setattr(
        equipment_admin_edit, "flush_pending_admin_audits",
        AsyncMock(return_value={"logged": 0, "pending": 0}),
    )
    await equipment_repository.update_action_text("xray", "structure", "نسخهٔ جدید ادمین اول")

    query = FakeQuery("equipment_edit_confirm:stale-text-token", chat_id=111, message_id=777)
    context = _make_context(user_data={
        "equipment_edit": {
            "device": "xray", "action": "structure", "line": "imaging_devices",
            "chat_id": 111, "message_id": 555,
            "original_text": "ساختار قدیمی", "check_expected_text": True,
            "pending_text": "نسخهٔ قدیمی ادمین دوم",
            "confirmation_token": "stale-text-token", "confirmation_message_id": 777,
            "operation_id": "stale-text-operation",
        },
    })

    result = await equipment_admin_edit.confirm_edit(_make_callback_update(query), context)

    assert result == ConversationHandler.END
    assert await equipment_repository.get_action_text("xray", "structure") == "نسخهٔ جدید ادمین اول"
    assert "equipment_edit" not in context.user_data
    assert any("تغییر کرده است" in item[1] for item in context.bot.sent_messages)


@pytest.mark.asyncio
async def test_confirm_photo_edit_rejects_stale_preview_when_another_admin_replaced_photo(
    temp_equipment_db, monkeypatch,
):
    import hashlib

    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["42"])
    monkeypatch.setattr(
        equipment_admin_edit, "flush_pending_admin_audits",
        AsyncMock(return_value={"logged": 0, "pending": 0}),
    )
    original_photo = (await equipment_repository.get_definition_with_photo("xray"))[1]
    expected_hash = hashlib.sha256(original_photo.encode("utf-8")).hexdigest()
    await equipment_repository.update_definition_photo("xray", b"\xff\xd8\xffnewer-photo")

    query = FakeQuery("equipment_photo_confirm", chat_id=111, message_id=777)
    context = _make_context(user_data={
        "equipment_edit": {
            "device": "xray", "action": "definition", "line": "imaging_devices",
            "chat_id": 111, "message_id": 555, "edit_mode": "photo",
            "pending_photo_data": b"\xff\xd8\xffstale-photo",
            "expected_photo_sha256": expected_hash, "check_expected_photo": True,
            "preview_message_id": 777, "operation_id": "stale-photo-operation",
        },
    })

    result = await equipment_admin_edit.confirm_photo_edit(_make_callback_update(query), context)

    assert result == ConversationHandler.END
    assert (await equipment_repository.get_definition_with_photo("xray"))[1] == b"\xff\xd8\xffnewer-photo"
    assert "equipment_edit" not in context.user_data
    assert any("تصویر دستگاه از زمان شروع" in item[1] for item in context.bot.sent_messages)


@pytest.mark.asyncio
async def test_confirm_edit_without_pending_text_is_rejected_defensively(temp_equipment_db):
    """محافظ دفاعی: اگه conversation قبلاً timeout/cancel شده باشه ولی
    دکمه‌ی قدیمی هنوز رو صفحه‌ست، نباید AttributeError/KeyError بده —
    نباید هم چیزی رو دیتابیس بنویسه."""
    query = FakeQuery("equipment_edit_confirm:expired-token")
    context = _make_context(user_data={})  # equipment_edit اصلاً وجود نداره
    update = _make_callback_update(query)

    result = await equipment_admin_edit.confirm_edit(update, context)

    assert result == ConversationHandler.END
    assert query.answers and query.answers[0][1] is True  # show_alert
    stored = await equipment_repository.get_action_text("xray", "structure")
    assert stored == "ساختار قدیمی"  # دست‌نخورده


@pytest.mark.asyncio
async def test_cancel_edit_confirmation_clears_state_without_saving(temp_equipment_db):
    query = FakeQuery("equipment_edit_cancel:latest-token")
    context = _make_context(user_data={
        "equipment_edit": {"device": "xray", "action": "structure", "line": "imaging_devices",
                            "chat_id": 111, "message_id": 555, "pending_text": "این نباید ذخیره بشه",
                            "confirmation_token": "latest-token", "confirmation_message_id": 555},
    })
    update = _make_callback_update(query)

    result = await equipment_admin_edit.cancel_edit_confirmation(update, context)

    assert result == ConversationHandler.END
    assert "equipment_edit" not in context.user_data
    assert query.edited_texts == ["لغو شد."]
    stored = await equipment_repository.get_action_text("xray", "structure")
    assert stored == "ساختار قدیمی"  # دست‌نخورده


@pytest.mark.asyncio
async def test_resending_text_while_awaiting_confirmation_replaces_the_pending_preview(temp_equipment_db, monkeypatch):
    """اگه ادمین به‌جای زدن دکمه دوباره متن بفرسته (مثلاً برای تصحیح یه
    تایپو)، باید pending_text جایگزین بشه و یه پیش‌نمایش تازه نشون داده
    بشه — بدون نیاز به /cancel و شروع دوباره."""
    monkeypatch.setattr(admin_actions_repository, "log_action", AsyncMock())
    context = _make_context(user_data={
        "equipment_edit": {"device": "xray", "action": "structure", "line": "imaging_devices",
                            "chat_id": 111, "message_id": 555, "pending_text": "نسخه‌ی اول با تایپو"},
    })
    update = _make_message_update("نسخه‌ی دوم، تصحیح‌شده")

    result = await equipment_admin_edit.receive_new_text(update, context)

    assert result == equipment_admin_edit.AWAITING_CONFIRMATION
    assert context.user_data["equipment_edit"]["pending_text"] == "نسخه‌ی دوم، تصحیح‌شده"
    # هنوز چیزی ذخیره نشده
    stored = await equipment_repository.get_action_text("xray", "structure")
    assert stored == "ساختار قدیمی"


# --- رگرسیون production واقعی: تپ رو دکمه‌ی ناوبری وسط ویرایش ---

@pytest.mark.parametrize("button_text", sorted(reply_keyboards.ALL_MENU_BUTTON_TEXTS))
@pytest.mark.asyncio
async def test_tapping_any_menu_button_mid_edit_cancels_cleanly_instead_of_crashing(
    button_text, temp_equipment_db, monkeypatch,
):
    """رگرسیون حیاتی: یک لاگ production واقعی نشون داد وقتی ادمین وسط
    ویرایش رو یه دکمه‌ی منو (مثلاً «بازگشت به صفحه قبل ⬅️»،
    «تجهیزات پزشکی 🩺»، «⚙️ سنسور ها و قطعات») می‌زد، اون متنِ دکمه
    به‌عنوان محتوای تازه به update_action_text پاس داده می‌شد و کرش
    می‌کرد — و چون conversation باز می‌موند، تپ رو *هر* دکمه‌ی دیگه‌ای هم
    دوباره همین اتفاق می‌افتاد (چرخه‌ی کرش پشت‌سرهم). این تست با تک‌تک
    متن‌های واقعی دکمه‌های منو (نه فقط یکی) این سناریو رو بازتولید و رفعش
    رو تایید می‌کنه — نه ذخیره‌ای انجام بشه، نه کرشی."""
    log_action_mock = AsyncMock()
    monkeypatch.setattr(admin_actions_repository, "log_action", log_action_mock)
    context = _make_context(user_data={
        "equipment_edit": {"device": "xray", "action": "structure", "line": "imaging_devices",
                            "chat_id": 111, "message_id": 555},
    })
    update = _make_message_update(button_text)

    result = await equipment_admin_edit.receive_new_text(update, context)

    assert result == ConversationHandler.END
    assert "equipment_edit" not in context.user_data
    log_action_mock.assert_not_called()
    stored = await equipment_repository.get_action_text("xray", "structure")
    assert stored == "ساختار قدیمی"  # دست‌نخورده — متن دکمه ذخیره نشده
    update.message.reply_text.assert_awaited_once()


@pytest.mark.asyncio
async def test_tapping_menu_button_mid_edit_also_cancels_from_confirmation_state(temp_equipment_db, monkeypatch):
    """همون سناریو، ولی وقتی ادمین از پیش‌نمایش (AWAITING_CONFIRMATION)
    عبور کرده و به‌جای زدن ✅/❌ رو یه دکمه‌ی منو می‌زنه — چون
    receive_new_text تو این حالت هم صدا زده می‌شه (برای اجازه‌ی
    بازنویسی)، باید همین‌جا هم درست کنسل بشه، نه اینکه pending_text قبلی
    رو با متن دکمه جایگزین کنه."""
    monkeypatch.setattr(admin_actions_repository, "log_action", AsyncMock())
    context = _make_context(user_data={
        "equipment_edit": {"device": "xray", "action": "structure", "line": "imaging_devices",
                            "chat_id": 111, "message_id": 555, "pending_text": "متن در انتظار تایید"},
    })
    update = _make_message_update(reply_keyboards.BACK_TO_MAIN_TEXT)

    result = await equipment_admin_edit.receive_new_text(update, context)

    assert result == ConversationHandler.END
    assert "equipment_edit" not in context.user_data
    stored = await equipment_repository.get_action_text("xray", "structure")
    assert stored == "ساختار قدیمی"


@pytest.mark.asyncio
async def test_handle_edit_timeout_preserves_state_for_another_chat():
    edit_state = {"device": "xray", "chat_id": 222}
    bot = SimpleNamespace(send_message=AsyncMock())
    context = _make_context(bot=bot, user_data={"equipment_edit": edit_state})
    update = SimpleNamespace(effective_chat=SimpleNamespace(id=111))

    await equipment_admin_edit.handle_edit_timeout(update, context)

    assert context.user_data["equipment_edit"] == edit_state
    bot.send_message.assert_awaited_once()
    assert bot.send_message.await_args.kwargs["chat_id"] == 111
    assert "پیش‌نویسِ گفت‌وگوی دیگر" in bot.send_message.await_args.kwargs["text"]


@pytest.mark.asyncio
async def test_handle_edit_timeout_clears_state_and_notifies():
    bot = SimpleNamespace(send_message=AsyncMock())
    context = _make_context(bot=bot, user_data={"equipment_edit": {"device": "xray"}})
    update = SimpleNamespace(effective_chat=SimpleNamespace(id=111))

    await equipment_admin_edit.handle_edit_timeout(update, context)

    assert "equipment_edit" not in context.user_data
    bot.send_message.assert_awaited_once()
    assert bot.send_message.await_args.kwargs["chat_id"] == 111



@pytest.mark.asyncio
async def test_revoked_admin_cannot_confirm_equipment_text_edit(temp_equipment_db, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["999"])
    query = FakeQuery("equipment_edit_confirm:latest-token", chat_id=111, message_id=555)
    context = _make_context(user_data={
        "equipment_edit": {
            "device": "xray", "action": "structure", "line": "imaging_devices",
            "chat_id": 111, "message_id": 555, "pending_text": "نباید ذخیره شود",
        },
    })
    update = _make_callback_update(query)

    result = await equipment_admin_edit.confirm_edit(update, context)

    assert result == ConversationHandler.END
    assert query.answers and query.answers[0][1] is True
    assert "equipment_edit" not in context.user_data
    assert await equipment_repository.get_action_text("xray", "structure") == "ساختار قدیمی"


@pytest.mark.asyncio
async def test_revoked_admin_cannot_prepare_equipment_text_edit(temp_equipment_db, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["999"])
    bot = FakeBot()
    context = _make_context(bot=bot, user_data={
        "equipment_edit": {
            "device": "xray", "action": "structure", "line": "imaging_devices",
            "chat_id": 111, "message_id": 555,
        },
    })
    update = _make_message_update("نباید پیش‌نمایش شود")

    result = await equipment_admin_edit.receive_new_text(update, context)

    assert result == ConversationHandler.END
    assert "equipment_edit" not in context.user_data
    assert not bot.rich_calls
    assert await equipment_repository.get_action_text("xray", "structure") == "ساختار قدیمی"



@pytest.mark.asyncio
async def test_old_text_preview_confirmation_cannot_save_newer_pending_text(temp_equipment_db, monkeypatch):
    monkeypatch.setattr(admin_actions_repository, "log_action", AsyncMock())
    context = _make_context(user_data={
        "equipment_edit": {
            "device": "xray", "action": "structure", "line": "imaging_devices",
            "chat_id": 111, "message_id": 555, "pending_text": "نسخه‌ی جدید",
            "confirmation_token": "new-token", "confirmation_message_id": 777,
        },
    })
    query = FakeQuery("equipment_edit_confirm:old-token", chat_id=111, message_id=555)

    result = await equipment_admin_edit.confirm_edit(_make_callback_update(query), context)

    assert result == equipment_admin_edit.AWAITING_CONFIRMATION
    assert query.answers and query.answers[-1][1] is True
    assert context.user_data["equipment_edit"]["pending_text"] == "نسخه‌ی جدید"
    assert await equipment_repository.get_action_text("xray", "structure") == "ساختار قدیمی"
    admin_actions_repository.log_action.assert_not_called()


@pytest.mark.asyncio
async def test_old_text_preview_cancel_cannot_cancel_newer_pending_text(temp_equipment_db):
    context = _make_context(user_data={
        "equipment_edit": {
            "device": "xray", "action": "structure", "line": "imaging_devices",
            "chat_id": 111, "message_id": 555, "pending_text": "نسخه‌ی جدید",
            "confirmation_token": "new-token", "confirmation_message_id": 777,
        },
    })
    query = FakeQuery("equipment_edit_cancel:old-token", chat_id=111, message_id=555)

    result = await equipment_admin_edit.cancel_edit_confirmation(_make_callback_update(query), context)

    assert result == equipment_admin_edit.AWAITING_CONFIRMATION
    assert query.answers and query.answers[-1][1] is True
    assert context.user_data["equipment_edit"]["pending_text"] == "نسخه‌ی جدید"
    assert await equipment_repository.get_action_text("xray", "structure") == "ساختار قدیمی"
