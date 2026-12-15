# tests/test_equipment_callbacks.py
#
# تست‌های سطح هندلر برای equipment_callbacks.py — با آبجکت‌های جعلی سبک‌وزن
# (نه کل کتابخانه‌ی تلگرام). دو محور اصلی:
# - اعتبارسنجی device/line در برابر درخت واقعی (نه فقط اعتماد به callback_data کاربر)
# - ترتیب امن ارسال عکس/حذف پیام قبلی در مسیر «معرفی دستگاه»

import asyncio
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from telegram.error import BadRequest, NetworkError

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_bot import config, equipment_tree  # noqa: E402
from bme_bot.handlers import equipment_callbacks  # noqa: E402
from bme_bot.utils import messages  # noqa: E402
from bme_bot.utils.operation_manager import (  # noqa: E402
    ManagedOperationManager,
    OPERATION_MANAGER_KEY,
)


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
        """CREATE TABLE information (
            name TEXT PRIMARY KEY, definition TEXT, photo TEXT, types TEXT, structure TEXT,
            operation TEXT, related_technologies TEXT, advantages_disadvantages TEXT, safety TEXT
        )"""
    )
    conn.execute(
        "INSERT INTO information VALUES (?,?,?,?,?,?,?,?,?)",
        ("xray", "تعریف اشعه ایکس", "PHOTO123", "انواع", "ساختار", "عملکرد", "تک مشابه", "مزایا", "ایمنی"),
    )
    # فاز M2: handle_device_click حالا maintenance_callbacks.with_maintenance_button
    # را هم صدا می‌زند که این دو جدول را می‌خواند — در تولید با
    # app._post_init/setup_maintenance_tables ساخته می‌شوند؛ اینجا دستی.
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
    def __init__(self, data):
        self.data = data
        self.answers = []
        self.deleted = False
        self.edited_text = None
        self.edited_reply_markup = None
        # _show_text_action حالا اول با edit_rich_message (که chat_id/
        # message_id مستقیم می‌خواد، نه query.edit_message_text) امتحان
        # می‌کنه — همون چیزی که یه CallbackQuery واقعی رو query.message داره.
        self.message = SimpleNamespace(message_id=999)

    async def answer(self, text=None, show_alert=False):
        self.answers.append((text, show_alert))

    async def delete_message(self):
        self.deleted = True

    async def edit_message_text(self, text, reply_markup=None, parse_mode=None):
        self.edited_text = text
        self.edited_reply_markup = reply_markup

    async def edit_message_reply_markup(self, reply_markup=None):
        self.edited_reply_markup = reply_markup


class FakeBot:
    def __init__(self, photo_should_fail=False, supports_rich=False):
        self.photo_should_fail = photo_should_fail
        self.sent_photos = []
        self.sent_photo_filenames = []
        self.sent_messages = []
        self.rich_calls = []
        # پیش‌فرض False: بدون این متد (مثل قبل)، edit_rich_message خودش
        # AttributeError رو می‌گیره و بی‌صدا به query.edit_message_text
        # قدیمی سقوط می‌کنه — یعنی بیشتر تست‌های موجود همچنان مسیر fallback
        # رو تست می‌کنن، نه چیزی نباید بشکنه. supports_rich=True برای
        # تست‌هایی که صراحتاً مسیر موفقِ Rich رو می‌خوان.
        if supports_rich:
            async def _do_api_request(method, payload):
                self.rich_calls.append((method, payload))
                return {"ok": True}

            self.do_api_request = AsyncMock(side_effect=_do_api_request)

    async def send_photo(self, chat_id, photo, caption=None, parse_mode=None, reply_markup=None, filename=None):
        if self.photo_should_fail:
            raise BadRequest("simulated invalid Telegram file_id")
        self.sent_photos.append((chat_id, photo, caption, reply_markup))
        self.sent_photo_filenames.append(filename)

    async def send_message(self, chat_id, text, parse_mode=None, reply_markup=None):
        self.sent_messages.append((chat_id, text))


class _PhotoQuery(FakeQuery):
    """پیام فعلی عکس است: ادیت متنی شکست می‌خورد و ترتیب رویدادها ثبت می‌شود."""

    def __init__(self, data, events):
        super().__init__(data)
        self.events = events

    async def edit_message_text(self, text, reply_markup=None, parse_mode=None):
        self.events.append("edit_failed")
        raise BadRequest("There is no text in the message to edit")

    async def delete_message(self):
        self.events.append("delete")
        self.deleted = True


class _OrderedBot(FakeBot):
    def __init__(self, events, send_fails=False):
        super().__init__()
        self.events = events
        self.send_fails = send_fails

    async def send_message(self, chat_id, text, parse_mode=None, reply_markup=None):
        self.events.append("send")
        if self.send_fails:
            raise RuntimeError("simulated send failure")
        await super().send_message(chat_id, text, parse_mode=parse_mode, reply_markup=reply_markup)


class _MarkdownRejectingBot(FakeBot):
    """ارسال Markdown را رد می‌کند اما متن بدون parse_mode را می‌پذیرد."""

    def __init__(self):
        super().__init__()
        self.send_calls = []

    async def send_message(self, chat_id, text, parse_mode=None, reply_markup=None):
        self.send_calls.append((chat_id, text, parse_mode, reply_markup))
        if parse_mode is not None:
            raise BadRequest("simulated Markdown parse rejection")
        self.sent_messages.append((chat_id, text))


class _RichSendBot(FakeBot):
    """ویرایش Rich و متنی روی عکس شکست می‌خورد؛ sendRichMessage موفق است."""

    def __init__(self, events):
        super().__init__()
        self.events = events

        async def _api(method, payload):
            if method == "sendRichMessage":
                self.events.append("rich_send")
                return {"ok": True}
            raise BadRequest("There is no text in the message to edit")

        self.do_api_request = AsyncMock(side_effect=_api)


def _significant(events):
    """async_retry ممکن است یک خطای ادیت را چند بار تکرار کند؛ برای ترتیب فقط
    رویدادهای مهم (ارسال/حذف) را مقایسه می‌کنیم."""
    return [e for e in events if e != "edit_failed"]


@pytest.mark.asyncio
async def test_photo_message_new_text_is_sent_before_old_photo_is_deleted(temp_equipment_db):
    events = []
    query = _PhotoQuery("xray:structure:imaging_devices", events)
    bot = _OrderedBot(events)
    update = make_update(query, bot)
    context = make_context(bot)

    await equipment_callbacks.handle_device_action(update, context, query.data)

    assert _significant(events) == ["send", "delete"]
    assert bot.sent_messages and bot.sent_messages[0][1] == "ساختار"
    assert not any(alert for _, alert in query.answers)


@pytest.mark.asyncio
async def test_photo_message_keeps_old_message_when_new_send_fails(temp_equipment_db):
    events = []
    query = _PhotoQuery("xray:structure:imaging_devices", events)
    bot = _OrderedBot(events, send_fails=True)
    update = make_update(query, bot)
    context = make_context(bot)

    await equipment_callbacks.handle_device_action(update, context, query.data)

    assert "delete" not in events
    assert query.deleted is False
    # callback یک‌بار پاسخ عادی گرفته؛ شکست ارسال هم با پیام جداگانه گزارش
    # می‌شود و نباید دوباره callback alert ارسال شود.
    assert query.answers == [(None, False)]


@pytest.mark.asyncio
async def test_photo_message_uses_rich_send_when_rich_edit_fails(temp_equipment_db):
    events = []
    query = _PhotoQuery("xray:structure:imaging_devices", events)
    bot = _RichSendBot(events)
    update = make_update(query, bot)
    context = make_context(bot)

    await equipment_callbacks.handle_device_action(update, context, query.data)

    assert _significant(events) == ["rich_send", "delete"]
    assert bot.sent_messages == []


def test_admin_definition_keyboard_exposes_independent_text_and_photo_edits(monkeypatch):
    from telegram import InlineKeyboardMarkup, InlineKeyboardButton

    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["42"])
    base = InlineKeyboardMarkup([[InlineKeyboardButton("بازگشت", callback_data="back")]])

    markup = equipment_callbacks.with_admin_edit_button(base, "xray", "definition", 42)
    buttons = [button for row in markup.inline_keyboard for button in row]
    by_text = {button.text: button.callback_data for button in buttons}

    assert by_text["✏️ ویرایش متن معرفی"] == "admin_edit_field:xray:definition"
    assert by_text["🖼 افزودن/تغییر تصویر"] == "admin_edit_photo:xray"


def test_non_admin_definition_keyboard_does_not_expose_edit_controls(monkeypatch):
    from telegram import InlineKeyboardMarkup, InlineKeyboardButton

    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["999"])
    base = InlineKeyboardMarkup([[InlineKeyboardButton("بازگشت", callback_data="back")]])

    markup = equipment_callbacks.with_admin_edit_button(base, "xray", "definition", 42)
    buttons = [button for row in markup.inline_keyboard for button in row]

    assert [button.text for button in buttons] == ["بازگشت"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("image", "expected_filename"),
    [
        (b"\xff\xd8\xffpersisted-jpeg", "equipment-photo.jpg"),
        (b"\x89PNG\r\n\x1a\npersisted-png", "equipment-photo.png"),
    ],
)
async def test_definition_image_blob_is_sent_with_mime_filename(
    temp_equipment_db, image, expected_filename,
):
    conn = sqlite3.connect(temp_equipment_db)
    conn.execute("UPDATE information SET photo = ? WHERE name = 'xray'", (image,))
    conn.commit()
    conn.close()

    query = FakeQuery("xray:definition:imaging_devices")
    bot = FakeBot()
    update = make_update(query, bot)
    context = make_context(bot)

    await equipment_callbacks.handle_device_action(update, context, query.data)

    assert bot.sent_photos
    assert bot.sent_photos[0][1] == image
    assert bot.sent_photos[0][2] == "تعریف اشعه ایکس"
    assert bot.sent_photo_filenames == [expected_filename]
    assert query.deleted is True

@pytest.mark.asyncio
async def test_definition_row_without_photo_is_shown_as_text_not_photo(temp_equipment_db):
    conn = sqlite3.connect(temp_equipment_db)
    conn.execute("UPDATE information SET photo = NULL WHERE name = 'xray'")
    conn.commit()
    conn.close()
    query = FakeQuery("xray:definition:imaging_devices")
    bot = FakeBot()
    update = make_update(query, bot)
    context = make_context(bot)

    await equipment_callbacks.handle_device_action(update, context, query.data)

    assert bot.sent_photos == []
    assert query.edited_text == "تعریف اشعه ایکس"


def make_update(query, bot):
    return SimpleNamespace(
        callback_query=query,
        effective_chat=SimpleNamespace(id=111),
        effective_user=SimpleNamespace(id=42),
    )


def make_context(bot):
    return SimpleNamespace(bot=bot, user_data={})


# --- یافته‌ی ۲: اعتبارسنجی device/line ---

@pytest.mark.asyncio
async def test_valid_device_and_line_is_accepted(temp_equipment_db):
    query = FakeQuery("xray:structure:imaging_devices")
    bot = FakeBot()
    update = make_update(query, bot)
    context = make_context(bot)

    await equipment_callbacks.handle_device_action(update, context, query.data)

    assert query.edited_text == "ساختار"
    # کد عمداً یک answer() خالی (بدون alert) می‌زنه تا اسپینر تلگرام بسته
    # بشه — این یه answer معمولی و بی‌خطره، نه یه پیام خطا؛ چیزی که واقعاً
    # نباید باشه یه alert=True‌ست.
    assert not any(alert for _, alert in query.answers)


@pytest.mark.asyncio
async def test_valid_device_and_line_uses_rich_edit_when_bot_supports_it(temp_equipment_db):
    """مسیر اصلی (نه fallback): وقتی bot از editMessageText+rich_message
    (Bot API 10.1) پشتیبانی می‌کنه، باید همونو صدا بزنه، نه
    query.edit_message_text قدیمی."""
    query = FakeQuery("xray:structure:imaging_devices")
    bot = FakeBot(supports_rich=True)
    update = make_update(query, bot)
    context = make_context(bot)

    await equipment_callbacks.handle_device_action(update, context, query.data)

    assert query.edited_text is None  # مسیر قدیمی اصلاً صدا زده نشد
    assert bot.rich_calls
    method, payload = bot.rich_calls[0]
    assert method == "editMessageText"
    assert payload["message_id"] == query.message.message_id
    assert payload["rich_message"]["markdown"] == "ساختار"


@pytest.mark.asyncio
async def test_fabricated_line_is_rejected_even_with_real_device_and_action(temp_equipment_db):
    """دستگاه و اکشن واقعی‌اند، ولی line ساختگی است (مثلاً از یک callback_data
    دستکاری‌شده) — نباید هیچ کیبورد/کوئری‌ای بر مبنای این line ساختگی بسازیم."""
    query = FakeQuery("xray:structure:this_menu_does_not_exist")
    bot = FakeBot()
    update = make_update(query, bot)
    context = make_context(bot)

    await equipment_callbacks.handle_device_action(update, context, query.data)

    assert query.edited_text is None
    assert query.answers and "نامعتبر" in query.answers[0][0]


@pytest.mark.asyncio
async def test_fabricated_device_is_rejected_even_with_real_line_and_action(temp_equipment_db):
    query = FakeQuery("totally_fake_device:structure:imaging_devices")
    bot = FakeBot()
    update = make_update(query, bot)
    context = make_context(bot)

    await equipment_callbacks.handle_device_action(update, context, query.data)

    assert query.edited_text is None
    assert query.answers and "نامعتبر" in query.answers[0][0]


@pytest.mark.asyncio
async def test_malformed_callback_data_without_enough_colons_is_rejected(temp_equipment_db):
    query = FakeQuery("xray")  # فقط یک تکه، نه سه‌تکه
    bot = FakeBot()
    update = make_update(query, bot)
    context = make_context(bot)

    await equipment_callbacks.handle_device_action(update, context, query.data)

    assert query.answers and "نامعتبر" in query.answers[0][0]


# --- یافته‌ی ۵: ترتیب امن ارسال عکس ---

@pytest.mark.asyncio
async def test_definition_photo_success_deletes_old_message(temp_equipment_db):
    query = FakeQuery("xray:definition:imaging_devices")
    bot = FakeBot(photo_should_fail=False)
    update = make_update(query, bot)
    context = make_context(bot)

    await equipment_callbacks.handle_device_action(update, context, query.data)

    assert bot.sent_photos, "عکس باید ارسال شده باشد"
    assert query.deleted is True, "پیام قبلی فقط پس از ارسال موفق باید حذف شود"


@pytest.mark.asyncio
async def test_definition_photo_failure_does_not_delete_old_message(temp_equipment_db):
    """یافته‌ی ۵: اگر send_photo شکست بخورد، پیام قبلی نباید حذف شود — کاربر
    باید همچنان کیبورد قبلی را داشته باشد، نه یک پیام گمشده."""
    query = FakeQuery("xray:definition:imaging_devices")
    bot = FakeBot(photo_should_fail=True)
    update = make_update(query, bot)
    context = make_context(bot)

    await equipment_callbacks.handle_device_action(update, context, query.data)

    assert not bot.sent_photos
    assert query.deleted is False, "پیام قبلی نباید حذف شود چون ارسال عکس شکست خورد"
    # عکس fail شد، اما متن معرفی باید روی همان پیام قابل‌مشاهده بماند.
    assert query.answers == [(None, False)]
    assert query.edited_text == "تعریف اشعه ایکس"
    assert bot.sent_messages == []


# --- ثبت آمار برای پنل ادمین ---

@pytest.mark.asyncio
async def test_device_click_logs_feature_usage(temp_equipment_db, monkeypatch):
    from unittest.mock import AsyncMock

    from bme_bot.db import feature_usage_repository

    log_usage_mock = AsyncMock()
    monkeypatch.setattr(feature_usage_repository, "log_usage", log_usage_mock)

    query = FakeQuery("xray")
    bot = FakeBot()
    update = make_update(query, bot)
    context = make_context(bot)

    await equipment_callbacks.handle_device_click(update, context, "xray")

    log_usage_mock.assert_awaited_once_with(42, "equipment", detail="xray")


# --- دکمه‌ی ویرایش ادمین ---

def _button_texts(markup):
    return [btn.text for row in markup.inline_keyboard for btn in row]


def _find_button(markup, callback_data):
    for row in markup.inline_keyboard:
        for btn in row:
            if btn.callback_data == callback_data:
                return btn
    return None


@pytest.mark.asyncio
async def test_admin_sees_edit_button_on_text_action(temp_equipment_db, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["42"])  # همان effective_user.id در make_update
    query = FakeQuery("xray:structure:imaging_devices")
    bot = FakeBot()
    update = make_update(query, bot)
    context = make_context(bot)

    await equipment_callbacks.handle_device_action(update, context, query.data)

    assert "✏️ ویرایش این متن" in _button_texts(query.edited_reply_markup)
    assert _find_button(query.edited_reply_markup, "admin_edit_field:xray:structure")


@pytest.mark.asyncio
async def test_non_admin_does_not_see_edit_button(temp_equipment_db, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["999"])  # effective_user.id=42 در لیست نیست
    query = FakeQuery("xray:structure:imaging_devices")
    bot = FakeBot()
    update = make_update(query, bot)
    context = make_context(bot)

    await equipment_callbacks.handle_device_action(update, context, query.data)

    assert "✏️ ویرایش این متن" not in _button_texts(query.edited_reply_markup)


@pytest.mark.asyncio
async def test_admin_sees_edit_button_on_definition_photo_view(temp_equipment_db, monkeypatch):
    """پوشش مسیر عکس الزامی بود — این‌جا هم دکمه باید ظاهر شود، نه فقط در
    شش اکشن متنی."""
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["42"])
    query = FakeQuery("xray:definition:imaging_devices")
    bot = FakeBot()
    update = make_update(query, bot)
    context = make_context(bot)

    await equipment_callbacks.handle_device_action(update, context, query.data)

    assert bot.sent_photos
    _, _, _, reply_markup = bot.sent_photos[0]
    assert _find_button(reply_markup, "admin_edit_field:xray:definition")


# --- محتوای خالی: ادمین باید بتونه پر کنه، کاربر عادی همون پیام قبلی ---

@pytest.mark.asyncio
async def test_admin_sees_edit_button_for_empty_text_field(temp_equipment_db, monkeypatch):
    """رگرسیون: قبلاً وقتی یه فیلد متنی خالی/NULL بود، حتی ادمین هم فقط
    «اطلاعاتی برای این بخش یافت نشد» می‌دید و هیچ راهی برای پر کردنش از تو
    بات نبود."""
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["42"])
    conn = sqlite3.connect(temp_equipment_db)
    conn.execute("UPDATE information SET structure = NULL WHERE name = 'xray'")
    conn.commit()
    conn.close()

    query = FakeQuery("xray:structure:imaging_devices")
    bot = FakeBot()
    update = make_update(query, bot)
    context = make_context(bot)

    await equipment_callbacks.handle_device_action(update, context, query.data)

    assert not query.answers or not any(alert for _, alert in query.answers)
    assert bot.sent_messages
    chat_id, text = bot.sent_messages[0]
    assert "هنوز محتوایی نداره" in text


@pytest.mark.asyncio
async def test_admin_empty_field_message_includes_edit_button(temp_equipment_db, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["42"])
    conn = sqlite3.connect(temp_equipment_db)
    conn.execute("UPDATE information SET structure = NULL WHERE name = 'xray'")
    conn.commit()
    conn.close()

    query = FakeQuery("xray:structure:imaging_devices")

    class _BotCapturingMarkup(FakeBot):
        def __init__(self):
            super().__init__()
            self.last_reply_markup = None

        async def send_message(self, chat_id, text, parse_mode=None, reply_markup=None):
            self.last_reply_markup = reply_markup
            await super().send_message(chat_id, text, parse_mode, reply_markup)

    bot = _BotCapturingMarkup()
    update = make_update(query, bot)
    context = make_context(bot)

    await equipment_callbacks.handle_device_action(update, context, query.data)

    assert _find_button(bot.last_reply_markup, "admin_edit_field:xray:structure")


@pytest.mark.asyncio
@pytest.mark.parametrize("empty_value", [None, "  \n\t "])
async def test_non_admin_still_sees_not_found_for_empty_text_field(
    temp_equipment_db, monkeypatch, empty_value,
):
    """NULL و متن فقط-فاصله باید هر دو برای کاربر عادی «یافت نشد» باشند."""
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["999"])  # 42 (effective_user.id) ادمین نیست
    conn = sqlite3.connect(temp_equipment_db)
    conn.execute(
        "UPDATE information SET structure = ? WHERE name = 'xray'",
        (empty_value,),
    )
    conn.commit()
    conn.close()

    query = FakeQuery("xray:structure:imaging_devices")
    bot = FakeBot()
    update = make_update(query, bot)
    context = make_context(bot)

    await equipment_callbacks.handle_device_action(update, context, query.data)

    assert not bot.sent_messages
    assert query.answers == [("اطلاعاتی برای این بخش یافت نشد.", True)]


@pytest.mark.asyncio
async def test_admin_sees_edit_button_for_empty_definition(temp_equipment_db, monkeypatch):
    """همون سناریو برای مسیر عکس (definition) — نه فقط یه ستون متنی خالیه،
    بلکه هم definition هم photo تهی هستن."""
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["42"])
    conn = sqlite3.connect(temp_equipment_db)
    conn.execute("UPDATE information SET definition = NULL, photo = NULL WHERE name = 'xray'")
    conn.commit()
    conn.close()

    query = FakeQuery("xray:definition:imaging_devices")
    bot = FakeBot()
    update = make_update(query, bot)
    context = make_context(bot)

    await equipment_callbacks.handle_device_action(update, context, query.data)

    assert not bot.sent_photos
    assert bot.sent_messages
    assert "هنوز محتوایی نداره" in bot.sent_messages[0][1]


@pytest.mark.asyncio
async def test_long_definition_still_sends_photo_and_separate_text(temp_equipment_db):
    long_definition = "معرفی دستگاه " * 160
    conn = sqlite3.connect(temp_equipment_db)
    conn.execute("UPDATE information SET definition = ? WHERE name = 'xray'", (long_definition,))
    conn.commit()
    conn.close()

    query = FakeQuery("xray:definition:imaging_devices")
    bot = FakeBot()
    update = make_update(query, bot)
    context = make_context(bot)

    await equipment_callbacks.handle_device_action(update, context, query.data)

    assert bot.sent_photos
    assert bot.sent_photos[0][2] is None
    assert bot.sent_messages
    assert long_definition.strip() in "".join(message[1] for message in bot.sent_messages)
    assert query.deleted is True


@pytest.mark.asyncio
async def test_invalid_markdown_uses_plain_text_fallback(temp_equipment_db):
    conn = sqlite3.connect(temp_equipment_db)
    conn.execute("UPDATE information SET structure = ? WHERE name = 'xray'", ("*ساختار* و متن",))
    conn.commit()
    conn.close()

    query = _PhotoQuery("xray:structure:imaging_devices", [])
    bot = _MarkdownRejectingBot()
    update = make_update(query, bot)
    context = make_context(bot)

    await equipment_callbacks.handle_device_action(update, context, query.data)

    plain_calls = [c for c in bot.send_calls if c[2] is None]
    assert plain_calls
    assert plain_calls[-1][1] == "ساختار و متن"
    assert query.deleted is True


@pytest.mark.asyncio
async def test_maintenance_lookup_failure_does_not_break_core_device_menu(temp_equipment_db, monkeypatch):
    monkeypatch.setattr(
        equipment_callbacks.maintenance_callbacks, "with_maintenance_button",
        AsyncMock(side_effect=RuntimeError("maintenance DB unavailable")),
    )
    query = FakeQuery("xray")
    bot = FakeBot()
    update = make_update(query, bot)
    context = make_context(bot)

    await equipment_callbacks.handle_device_click(update, context, "xray")

    assert query.edited_reply_markup is not None
    callbacks = [
        button.callback_data
        for row in query.edited_reply_markup.inline_keyboard
        for button in row
    ]
    assert len([value for value in callbacks if value.startswith("xray:")]) == 7
    assert not any(alert for _, alert in query.answers)


@pytest.mark.asyncio
async def test_ambiguous_rich_send_does_not_fall_back_to_duplicate_plain_message(temp_equipment_db):
    query = _PhotoQuery("xray:structure:imaging_devices", [])
    bot = FakeBot()
    bot.do_api_request = AsyncMock(side_effect=NetworkError("read timed out"))
    update = make_update(query, bot)
    context = make_context(bot)

    await equipment_callbacks.handle_device_action(update, context, query.data)

    # editRich's outcome is unknown: neither another content send nor an old
    # message delete is safe.
    assert not any("ساختار" in message[1] for message in bot.sent_messages)
    assert bot.sent_messages  # a non-content status notice is allowed
    assert query.deleted is False
    assert query.answers == [(None, False)]


@pytest.mark.asyncio
async def test_partial_chunk_send_failure_cleans_up_previously_sent_chunks():
    class _PartialSendBot:
        def __init__(self):
            self.send_count = 0
            self.deleted_message_ids = []

        async def send_message(self, chat_id, text, parse_mode=None, reply_markup=None):
            self.send_count += 1
            if self.send_count == 2:
                raise RuntimeError("simulated second chunk failure")
            return SimpleNamespace(message_id=500 + self.send_count)

        async def delete_message(self, chat_id, message_id):
            self.deleted_message_ids.append(message_id)

    bot = _PartialSendBot()
    context = SimpleNamespace(bot=bot)

    result = await equipment_callbacks._send_new_text_message(
        context,
        111,
        "ا" * 4097,
        None,
        "xray",
        "structure",
        use_rich=False,
    )

    assert result.status is equipment_callbacks.DeliveryStatus.UNKNOWN
    assert bot.send_count == 2
    assert bot.deleted_message_ids == [501]



@pytest.mark.asyncio
async def test_definition_without_photo_supports_rich_markdown(temp_equipment_db):
    conn = sqlite3.connect(temp_equipment_db)
    conn.execute(
        "UPDATE information SET definition = ?, photo = NULL WHERE name = 'xray'",
        ("## معرفی دستگاه\n\n**ویژگی‌ها**\n\n| نوع | توضیح |\n|---|---|\n| دیجیتال | متن |",),
    )
    conn.commit()
    conn.close()

    query = FakeQuery("xray:definition:imaging_devices")
    bot = FakeBot(supports_rich=True)
    update = make_update(query, bot)
    context = make_context(bot)

    await equipment_callbacks.handle_device_action(update, context, query.data)

    assert bot.rich_calls
    method, payload = bot.rich_calls[0]
    assert method == "editMessageText"
    assert payload["rich_message"]["markdown"].startswith("## معرفی دستگاه")
    assert query.edited_text is None

    conn = sqlite3.connect(temp_equipment_db)
    conn.execute("UPDATE information SET structure = ? WHERE name = 'xray'", ("*ساختار* و متن",))
    conn.commit()
    conn.close()

    query = _PhotoQuery("xray:structure:imaging_devices", [])
    bot = _MarkdownRejectingBot()
    update = make_update(query, bot)
    context = make_context(bot)

    await equipment_callbacks.handle_device_action(update, context, query.data)

    plain_calls = [c for c in bot.send_calls if c[2] is None]
    assert plain_calls
    assert plain_calls[-1][1] == "ساختار و متن"
    assert query.deleted is True


@pytest.mark.asyncio
async def test_maintenance_lookup_failure_does_not_break_core_device_menu(temp_equipment_db, monkeypatch):
    monkeypatch.setattr(
        equipment_callbacks.maintenance_callbacks, "with_maintenance_button",
        AsyncMock(side_effect=RuntimeError("maintenance DB unavailable")),
    )
    query = FakeQuery("xray")
    bot = FakeBot()
    update = make_update(query, bot)
    context = make_context(bot)

    await equipment_callbacks.handle_device_click(update, context, "xray")

    assert query.edited_reply_markup is not None
    callbacks = [
        button.callback_data
        for row in query.edited_reply_markup.inline_keyboard
        for button in row
    ]
    assert len([value for value in callbacks if value.startswith("xray:")]) == 7
    assert not any(alert for _, alert in query.answers)


@pytest.mark.asyncio
async def test_ambiguous_rich_send_does_not_fall_back_to_duplicate_plain_message(temp_equipment_db):
    query = _PhotoQuery("xray:structure:imaging_devices", [])
    bot = FakeBot()
    bot.do_api_request = AsyncMock(side_effect=NetworkError("read timed out"))
    update = make_update(query, bot)
    context = make_context(bot)

    await equipment_callbacks.handle_device_action(update, context, query.data)

    # editRich's outcome is unknown: neither another content send nor an old
    # message delete is safe.
    assert not any("ساختار" in message[1] for message in bot.sent_messages)
    assert bot.sent_messages  # a non-content status notice is allowed
    assert query.deleted is False
    assert query.answers == [(None, False)]


@pytest.mark.asyncio
async def test_partial_chunk_send_failure_cleans_up_previously_sent_chunks():
    class _PartialSendBot:
        def __init__(self):
            self.send_count = 0
            self.deleted_message_ids = []

        async def send_message(self, chat_id, text, parse_mode=None, reply_markup=None):
            self.send_count += 1
            if self.send_count == 2:
                raise RuntimeError("simulated second chunk failure")
            return SimpleNamespace(message_id=500 + self.send_count)

        async def delete_message(self, chat_id, message_id):
            self.deleted_message_ids.append(message_id)

    bot = _PartialSendBot()
    context = SimpleNamespace(bot=bot)

    result = await equipment_callbacks._send_new_text_message(
        context,
        111,
        "ا" * 4097,
        None,
        "xray",
        "structure",
        use_rich=False,
    )

    assert result.status is equipment_callbacks.DeliveryStatus.UNKNOWN
    assert bot.send_count == 2
    assert bot.deleted_message_ids == [501]



@pytest.mark.asyncio
async def test_definition_without_photo_supports_rich_markdown(temp_equipment_db):
    conn = sqlite3.connect(temp_equipment_db)
    conn.execute(
        "UPDATE information SET definition = ?, photo = NULL WHERE name = 'xray'",
        ("## معرفی دستگاه\n\n**ویژگی‌ها**\n\n| نوع | توضیح |\n|---|---|\n| دیجیتال | متن |",),
    )
    conn.commit()
    conn.close()

    query = FakeQuery("xray:definition:imaging_devices")
    bot = FakeBot(supports_rich=True)
    update = make_update(query, bot)
    context = make_context(bot)

    await equipment_callbacks.handle_device_action(update, context, query.data)

    assert bot.rich_calls
    method, payload = bot.rich_calls[0]
    assert method == "editMessageText"
    assert payload["rich_message"]["markdown"].startswith("## معرفی دستگاه")
    assert query.edited_text is None



@pytest.mark.asyncio
async def test_long_equipment_text_chunks_respect_chat_send_interval(monkeypatch):
    send_slots = []

    async def fake_wait(chat_id, interval_seconds):
        send_slots.append((chat_id, interval_seconds))

    monkeypatch.setattr(equipment_callbacks, "wait_for_equipment_chat_send", fake_wait)

    class _RecordingBot:
        def __init__(self):
            self.messages = []

        async def send_message(self, chat_id, text, parse_mode=None, reply_markup=None):
            self.messages.append(text)
            return SimpleNamespace(message_id=100 + len(self.messages))

    bot = _RecordingBot()
    result = await equipment_callbacks._send_new_text_message(
        SimpleNamespace(bot=bot),
        111,
        "ا" * 8193,
        None,
        "xray",
        "structure",
        use_rich=False,
        min_interval_seconds=3.1,  # group/supergroup safe pacing
    )

    assert result.status is equipment_callbacks.DeliveryStatus.SENT
    assert len(bot.messages) == 3
    assert send_slots == [(111, 3.1)] * 3


@pytest.mark.asyncio
async def test_cancelled_equipment_chunk_send_removes_only_confirmed_chunks():
    second_send_started = asyncio.Event()
    never_release = asyncio.Event()

    class _BlockingChunkBot:
        def __init__(self):
            self.send_count = 0
            self.deleted_message_ids = []

        async def send_message(self, chat_id, text, parse_mode=None, reply_markup=None):
            self.send_count += 1
            if self.send_count == 1:
                return SimpleNamespace(message_id=501)
            second_send_started.set()
            await never_release.wait()
            return SimpleNamespace(message_id=502)

        async def delete_message(self, chat_id, message_id):
            self.deleted_message_ids.append(message_id)

    bot = _BlockingChunkBot()
    task = asyncio.create_task(
        equipment_callbacks._send_new_text_message(
            SimpleNamespace(bot=bot),
            111,
            "ا" * 8193,
            None,
            "xray",
            "structure",
            use_rich=False,
            min_interval_seconds=0,
        )
    )
    await second_send_started.wait()
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    # The second request was interrupted and has no confirmed message ID;
    # only the first, definitely delivered chunk is safe to remove.
    assert bot.deleted_message_ids == [501]


@pytest.mark.asyncio
async def test_long_definition_text_failure_does_not_trigger_second_fallback(
    temp_equipment_db, monkeypatch,
):
    async def no_wait(_chat_id, _interval_seconds):
        return None

    monkeypatch.setattr(equipment_callbacks, "wait_for_equipment_chat_send", no_wait)
    long_definition = "معرفی دستگاه " * 120
    conn = sqlite3.connect(temp_equipment_db)
    conn.execute(
        "UPDATE information SET definition = ?, photo = ? WHERE name = 'xray'",
        (long_definition, b"\xff\xd8\xfftest-photo"),
    )
    conn.commit()
    conn.close()

    class _FailingDefinitionTextBot(FakeBot):
        def __init__(self):
            super().__init__()
            self.content_send_attempts = []
            self.deleted_message_ids = []

        async def send_photo(
            self, chat_id, photo, caption=None, parse_mode=None,
            reply_markup=None, filename=None,
        ):
            self.sent_photos.append((chat_id, photo, caption, reply_markup))
            return SimpleNamespace(message_id=701)

        async def send_message(self, chat_id, text, parse_mode=None, reply_markup=None):
            if text.startswith("معرفی دستگاه"):
                self.content_send_attempts.append((text, parse_mode))
                raise BadRequest("simulated explicit text rejection")
            self.sent_messages.append((chat_id, text))
            return SimpleNamespace(message_id=702)

        async def delete_message(self, chat_id, message_id):
            self.deleted_message_ids.append(message_id)

    query = FakeQuery("xray:definition:imaging_devices")
    bot = _FailingDefinitionTextBot()
    update = make_update(query, bot)
    context = make_context(bot)

    await equipment_callbacks.handle_device_action(update, context, query.data)

    # The photo was confirmed, but the introduction text was rejected.
    # Delete the photo, preserve the original menu, and do not enter a second
    # fallback path that may duplicate chunks whose cleanup was uncertain.
    assert bot.deleted_message_ids == [701]
    assert len(bot.content_send_attempts) == 2  # Markdown attempt + safe plain fallback
    assert query.edited_text is None
    assert query.deleted is False
    assert bot.sent_messages  # a non-content delivery notice was sent


@pytest.mark.asyncio
async def test_equipment_content_route_runs_as_managed_task_and_blocks_duplicate(
    temp_equipment_db,
):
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

        async def send_message(self, chat_id, text, parse_mode=None, reply_markup=None):
            self.send_started.set()
            await self.release_send.wait()
            await super().send_message(chat_id, text, parse_mode, reply_markup)

    bot = _BlockingBot()
    query = _PhotoQuery("xray:structure:imaging_devices", [])
    update = make_update(query, bot)
    context = make_context(bot)
    context.application = _ManagedApplication()

    # route returns while the content send is still blocked; the update
    # dispatcher is therefore free to receive /cancel and other users' updates.
    assert await equipment_callbacks.route(update, context, query.data)
    task = manager._tasks[42]
    await bot.send_started.wait()
    assert query.answers == [(None, False)]
    assert manager.active_count == 1

    # A second tap from the same user is rejected while the original display
    # operation is active, preventing a duplicate copy of the same content.
    duplicate_query = _PhotoQuery("xray:structure:imaging_devices", [])
    duplicate_update = make_update(duplicate_query, bot)
    assert await equipment_callbacks.route(
        duplicate_update, context, duplicate_query.data,
    )
    assert duplicate_query.answers and duplicate_query.answers[-1][1] is True
    assert manager.active_count == 1

    # Navigation on the same message is also guarded while the previous
    # delivery owns it, so the background task cannot later delete/overwrite
    # a screen the user has already navigated to.
    navigation_query = FakeQuery("xray")
    navigation_update = make_update(navigation_query, bot)
    assert await equipment_callbacks.route(navigation_update, context, "xray")
    assert navigation_query.answers and navigation_query.answers[-1][1] is True
    assert navigation_query.edited_reply_markup is None

    bot.release_send.set()
    await task
    await asyncio.sleep(0)
    assert len(bot.sent_messages) == 1
    assert manager.active_count == 0



@pytest.mark.asyncio
async def test_long_definition_without_rich_send_still_uses_legacy_markdown():
    class _CapturingBot:
        def __init__(self):
            self.messages = []

        async def send_message(self, chat_id, text, parse_mode=None, reply_markup=None):
            self.messages.append((text, parse_mode))
            return SimpleNamespace(message_id=100 + len(self.messages))

    bot = _CapturingBot()
    source = "## معرفی دستگاه\n\n**ویژگی‌ها**\n\n" + ("توضیح دستگاه " * 120)
    result = await equipment_callbacks._send_new_text_message(
        SimpleNamespace(bot=bot),
        111,
        source,
        None,
        "xray",
        "definition",
        use_rich=False,
        min_interval_seconds=0,
    )

    assert result.status is equipment_callbacks.DeliveryStatus.SENT
    assert bot.messages
    sent_text = "".join(text for text, _parse_mode in bot.messages)
    assert "##" not in sent_text
    assert "**" not in sent_text
    assert "*معرفی دستگاه*" in sent_text
    assert "*ویژگی‌ها*" in sent_text



@pytest.mark.asyncio
@pytest.mark.parametrize("bad_photo", [b"not-a-jpeg-or-png"])
async def test_invalid_stored_photo_falls_back_to_valid_definition_text(
    temp_equipment_db, bad_photo,
):
    conn = sqlite3.connect(temp_equipment_db)
    conn.execute(
        "UPDATE information SET photo = ? WHERE name = 'xray'",
        (bad_photo,),
    )
    conn.commit()
    conn.close()

    query = FakeQuery("xray:definition:imaging_devices")
    bot = FakeBot()
    update = make_update(query, bot)
    context = make_context(bot)

    await equipment_callbacks.handle_device_action(update, context, query.data)

    assert bot.sent_photos == []
    assert query.edited_text == "تعریف اشعه ایکس"


@pytest.mark.asyncio
async def test_equipment_navigation_does_not_wait_for_chat_session(temp_equipment_db):
    from bme_bot.utils.equipment_delivery import equipment_chat_delivery_session

    query = FakeQuery("xray")
    bot = FakeBot()
    async with equipment_chat_delivery_session(111):
        assert await asyncio.wait_for(
            equipment_callbacks.route(make_update(query, bot), make_context(bot), query.data),
            timeout=1,
        )
    assert query.answers and query.answers[-1][1] is True
    assert query.edited_reply_markup is None
