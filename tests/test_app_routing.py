# tests/test_app_routing.py
#
# این تست‌ها تضمین می‌کنند که هر دکمه‌ی واقعاً رندرشده در یک کیبورد، دقیقاً
# یک هندلر در app._BUTTON_HANDLERS دارد — به‌خصوص دو دکمه‌ی «بازگشت» که
# متن‌شان فقط در یک فاصله فرق دارد.

import datetime
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from telegram import Update
from telegram.error import NetworkError

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_bot import app  # noqa: E402
from bme_bot.handlers import admin  # noqa: E402
from bme_bot.handlers import admin_health  # noqa: E402
from bme_bot.keyboards import reply_keyboards  # noqa: E402


@pytest.fixture(autouse=True)
def _keep_startup_tests_off_the_real_equipment_outbox(monkeypatch):
    monkeypatch.setattr(
        app, "flush_pending_admin_audits",
        AsyncMock(return_value={"logged": 0, "pending": 0}),
    )
    monkeypatch.setattr(app, "setup_ai_registry_tables", AsyncMock())


def _all_rendered_button_texts():
    """تمام متن‌هایی که واقعاً در یکی از کیبوردهای ریپلای رندر می‌شوند."""
    texts = set()
    for keyboard in (
        reply_keyboards.MAIN_MENU_BUTTONS,
        reply_keyboards.EDUCATION_MENU_BUTTONS,
        reply_keyboards.SENSORS_COMPONENTS_MENU_BUTTONS,
        reply_keyboards.TOOLS_MENU_BUTTONS,
    ):
        for row in keyboard:
            for btn in row:
                texts.add(btn.text)
    return texts


def test_every_rendered_button_has_a_handler():
    rendered = _all_rendered_button_texts()
    missing = rendered - set(app._BUTTON_HANDLERS.keys())
    assert not missing, f"این دکمه‌ها رندر می‌شوند ولی در _BUTTON_HANDLERS هندلر ندارند: {missing}"


def test_the_two_back_buttons_are_distinct_strings():
    """اگر این دو رشته یک روز به اشتباه یکسان شوند (مثلاً فاصله‌ی حیاتی حذف
    شود)، این تست بلافاصله fail می‌شود."""
    assert reply_keyboards.BACK_TO_MAIN_TEXT != reply_keyboards.BACK_TO_EDUCATION_TEXT


def test_back_buttons_route_to_correct_distinct_handlers():
    main_handler = app._BUTTON_HANDLERS[reply_keyboards.BACK_TO_MAIN_TEXT]
    education_handler = app._BUTTON_HANDLERS[reply_keyboards.BACK_TO_EDUCATION_TEXT]

    assert main_handler is not education_handler
    assert main_handler.__name__ == "handle_back_to_main"
    assert education_handler.__name__ == "handle_back_to_education"


# ============================== _post_init: زمان‌بندی خلاصه‌ی روزانه ==============================

def test_button_handlers_has_no_orphaned_keys():
    """همه‌ی کلیدهای _BUTTON_HANDLERS باید واقعاً در یک کیبورد رندر شوند —
    هیچ کلید یتیمی مجاز نیست."""
    rendered = _all_rendered_button_texts()
    orphaned = set(app._BUTTON_HANDLERS.keys()) - rendered
    assert not orphaned, f"کلیدهای غیرمنتظره در _BUTTON_HANDLERS: {orphaned}"


@pytest.mark.asyncio
async def test_post_init_schedules_daily_summary_job(monkeypatch):
    """بند ۱.۱-ج: _post_init باید send_daily_summary را روی job_queue واقعی
    application با run_daily ثبت کند — مطمئن شدن از این‌که این «سیم‌کشی» به
    سادگی فراموش/جابه‌جا نشده، نه این‌که خودِ زمان‌بندی واقعی JobQueue را
    دوباره تست کند (آن رفتار مال خودِ PTB است)."""
    monkeypatch.setattr(app, "setup_users_database", AsyncMock())
    registry_setup = AsyncMock()
    monkeypatch.setattr(app, "setup_ai_registry_tables", registry_setup)

    run_daily_mock = Mock()
    fake_application = SimpleNamespace(job_queue=SimpleNamespace(run_daily=run_daily_mock, run_monthly=Mock()))

    await app._post_init(fake_application)
    registry_setup.assert_awaited_once()

    calls = {c.args[0]: c for c in run_daily_mock.call_args_list}
    kwargs = calls[admin.send_daily_summary].kwargs
    assert kwargs["time"].hour == 9
    assert str(kwargs["time"].tzinfo) == "Asia/Tehran"


@pytest.mark.asyncio
async def test_post_init_schedules_weekly_backup_job(monkeypatch):
    monkeypatch.setattr(app, "setup_users_database", AsyncMock())
    monkeypatch.setattr(app.config, "BACKUP_ENABLED", True)

    run_daily_mock = Mock()
    fake_application = SimpleNamespace(job_queue=SimpleNamespace(run_daily=run_daily_mock, run_monthly=Mock()))

    await app._post_init(fake_application)

    calls = {c.args[0]: c for c in run_daily_mock.call_args_list}
    kwargs = calls[app.db_backup.run_weekly_backup].kwargs
    assert kwargs["days"] == (app.config.BACKUP_WEEKDAY,)
    assert kwargs["time"].hour == app.config.BACKUP_HOUR
    assert str(kwargs["time"].tzinfo) == "Asia/Tehran"


@pytest.mark.asyncio
async def test_post_init_skips_weekly_backup_when_disabled(monkeypatch):
    monkeypatch.setattr(app, "setup_users_database", AsyncMock())
    monkeypatch.setattr(app.config, "BACKUP_ENABLED", False)

    run_daily_mock = Mock()
    fake_application = SimpleNamespace(job_queue=SimpleNamespace(run_daily=run_daily_mock, run_monthly=Mock()))

    await app._post_init(fake_application)

    assert app.db_backup.run_weekly_backup not in [c.args[0] for c in run_daily_mock.call_args_list]



def test_application_builder_configures_get_updates_timeouts(monkeypatch):
    """getUpdates has a separate request object and must not keep PTB's 5s default."""
    calls = {}
    built_application = object()

    class FakeBuilder:
        def __getattr__(self, method_name):
            if method_name == "build":
                return lambda: built_application

            def setter(value):
                calls[method_name] = value
                return self

            return setter

    fake_builder = FakeBuilder()
    monkeypatch.setattr(app, "Application", SimpleNamespace(builder=lambda: fake_builder))
    monkeypatch.setattr(app.config, "TELEGRAM_BOT_TOKEN", "123456:unit-test-token")

    assert app._build_application() is built_application
    assert calls["read_timeout"] == app._READ_TIMEOUT
    assert calls["get_updates_read_timeout"] == app._GET_UPDATES_READ_TIMEOUT
    assert calls["get_updates_connect_timeout"] == app._CONNECT_TIMEOUT
    assert calls["get_updates_write_timeout"] == app._WRITE_TIMEOUT
    assert calls["get_updates_pool_timeout"] == app._POOL_TIMEOUT
    assert calls["application_class"] is app.ManagedApplication
    assert app._GET_UPDATES_READ_TIMEOUT > app._POLLING_TIMEOUT_SECONDS



@pytest.mark.asyncio
async def test_describe_update_identifies_telegram_network_cause():
    class ReadError(Exception):
        pass

    class NetworkError(Exception):
        pass

    try:
        try:
            raise ReadError("read failed")
        except ReadError as cause:
            raise NetworkError("telegram request failed") from cause
    except NetworkError as error:
        label = await app._describe_update(None, error)

    assert label == "telegram_network:NetworkError:ReadError"



@pytest.mark.asyncio
async def test_global_error_handler_records_but_does_not_notify_for_polling_network_errors(monkeypatch):
    error = NetworkError("httpx.ReadError")
    report_error = AsyncMock()
    monkeypatch.setattr(app.error_reporting, "report_error", report_error)

    context = SimpleNamespace(error=error)
    await app.global_error_handler(None, context)

    report_error.assert_awaited_once_with(
        context, error,
        context_label="telegram_network:NetworkError:unknown",
        notify_admin=False,
    )


@pytest.mark.asyncio
async def test_post_init_schedules_weekly_equipment_backup_job(monkeypatch):
    monkeypatch.setattr(app, "setup_users_database", AsyncMock())
    monkeypatch.setattr(app, "setup_maintenance_tables", AsyncMock())
    monkeypatch.setattr(app.admin_utils, "load_dynamic_admins", AsyncMock())
    monkeypatch.setattr(app.config, "EQUIPMENT_BACKUP_ENABLED", True)
    monkeypatch.setattr(app.config, "EQUIPMENT_BACKUP_WEEKDAY", 4)
    monkeypatch.setattr(app.config, "EQUIPMENT_BACKUP_HOUR", 4)

    run_daily_mock = Mock()
    fake_application = SimpleNamespace(job_queue=SimpleNamespace(run_daily=run_daily_mock, run_monthly=Mock()))
    await app._post_init(fake_application)

    calls = {call.args[0]: call for call in run_daily_mock.call_args_list}
    kwargs = calls[app.db_backup.run_weekly_equipment_backup].kwargs
    assert kwargs["days"] == (4,)
    assert kwargs["time"].hour == 4
    assert kwargs["time"].minute == 0
    assert kwargs["name"] == "weekly_equipment_backup"



def test_tehran_schedule_time_uses_the_real_local_offset():
    """Avoid pytz's historical LMT offset when building recurring jobs."""
    now = datetime.datetime.now(app._TEHRAN_TIMEZONE)
    scheduled_time = app._tehran_time(4, 0)

    actual = datetime.datetime.combine(now.date(), scheduled_time)
    expected = app._TEHRAN_TIMEZONE.localize(
        datetime.datetime.combine(now.date(), datetime.time(4, 0))
    )

    assert actual.utcoffset() == expected.utcoffset()


@pytest.mark.asyncio
async def test_cancel_pending_action_clears_one_shot_user_states():
    user_data = {
        "awaiting_request": True,
        "awaiting_ai_question": True,
        "ai_question_text": "private question",
        "awaiting_ocr_image": True,
        "awaiting_stt_voice": True,
        "awaiting_quiz_count": True,
        "awaiting_quiz_text": True,
        "quiz_question_count": 5,
        "awaiting_jozve_audio": True,
    }
    message = SimpleNamespace(reply_text=AsyncMock())
    update = SimpleNamespace(effective_message=message)
    context = SimpleNamespace(user_data=user_data)

    await app.cancel_pending_action(update, context)

    assert user_data == {}
    message.reply_text.assert_awaited_once()
    assert "لغو شد" in message.reply_text.await_args.args[0]


@pytest.mark.asyncio
async def test_cancel_without_pending_action_returns_clear_feedback():
    message = SimpleNamespace(reply_text=AsyncMock())
    update = SimpleNamespace(effective_message=message)
    context = SimpleNamespace(user_data={})

    await app.cancel_pending_action(update, context)

    assert "عملیات منتظری" in message.reply_text.await_args.args[0]


@pytest.mark.asyncio
async def test_cancel_in_conversation_fallback_cancels_managed_operation():
    import asyncio

    from bme_bot.utils.operation_manager import ManagedOperationManager

    manager = ManagedOperationManager(cancel_grace_seconds=1)
    started = asyncio.Event()
    blocker = asyncio.Event()

    class FakeApplication:
        bot_data = {"managed_operations": manager}

        def create_task(self, coroutine, *, update=None, name=None):
            return asyncio.create_task(coroutine, name=name)

    async def operation():
        started.set()
        await blocker.wait()

    application = FakeApplication()
    message = SimpleNamespace(
        text="/cancel",
        reply_text=AsyncMock(),
    )
    update = SimpleNamespace(
        message=message,
        effective_message=message,
        effective_user=SimpleNamespace(id=4242),
        callback_query=None,
    )
    context = SimpleNamespace(
        user_data={},
        application=application,
    )
    assert manager.submit(
        application,
        user_id=4242,
        feature="ocr",
        operation=operation(),
        update=update,
    )
    await started.wait()

    await admin.end_search(update, context)

    assert manager.active_count == 0
    assert message.reply_text.await_count == 1


@pytest.mark.asyncio
async def test_admin_service_health_test_runs_as_managed_operation(monkeypatch):
    import asyncio

    from bme_bot.utils.operation_manager import ManagedOperationManager

    manager = ManagedOperationManager()
    blocker = asyncio.Event()

    class FakeApplication:
        bot_data = {"managed_operations": manager}

        def create_task(self, coroutine, *, update=None, name=None):
            return asyncio.create_task(coroutine, name=name)

    query = SimpleNamespace(
        data="admin_menu:health_test",
        answer=AsyncMock(),
        edit_message_text=AsyncMock(),
    )
    update = SimpleNamespace(
        callback_query=query,
        effective_user=SimpleNamespace(id=999),
    )
    application = FakeApplication()
    context = SimpleNamespace(
        application=application,
        user_data={},
    )
    monkeypatch.setattr(admin, "is_admin", lambda user_id: True)

    async def format_result():
        await blocker.wait()
        return "نتیجهٔ تست"

    monkeypatch.setattr(admin_health, "_format_service_test_message", format_result)

    await admin.handle_admin_menu_callback(update, context)

    assert query.answer.await_count == 1
    assert manager.active_count == 1
    task = manager._tasks[999]
    assert not task.done()
    blocker.set()
    await task
    await asyncio.sleep(0)
    assert manager.active_count == 0
    assert query.edit_message_text.await_args.args[0] == "نتیجهٔ تست"


@pytest.mark.asyncio
async def test_admin_service_health_test_cancellation_clears_progress(monkeypatch):
    import asyncio

    from bme_bot.utils.operation_manager import ManagedOperationManager

    manager = ManagedOperationManager(cancel_grace_seconds=1)

    class FakeApplication:
        bot_data = {"managed_operations": manager}

        def create_task(self, coroutine, *, update=None, name=None):
            return asyncio.create_task(coroutine, name=name)

    query = SimpleNamespace(
        data="admin_menu:health_test",
        answer=AsyncMock(),
        edit_message_text=AsyncMock(),
    )
    update = SimpleNamespace(
        callback_query=query,
        effective_user=SimpleNamespace(id=1000),
    )
    context = SimpleNamespace(application=FakeApplication(), user_data={})
    started = asyncio.Event()
    blocker = asyncio.Event()
    monkeypatch.setattr(admin, "is_admin", lambda user_id: True)

    async def blocked_test():
        started.set()
        await blocker.wait()
        return "نتیجهٔ تست"

    monkeypatch.setattr(admin_health, "_format_service_test_message", blocked_test)

    await admin.handle_admin_menu_callback(update, context)
    await started.wait()
    assert await manager.cancel_user(1000)

    assert query.edit_message_text.await_args_list[-1].args[0] == "❌ تست سرویس‌ها لغو شد."
    assert manager.active_count == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ("awaiting_ocr_image", "منتظر عکس"),
        ("awaiting_stt_voice", "منتظر پیام صوتی"),
        ("awaiting_jozve_audio", "منتظر ویس"),
        ("awaiting_quiz_count", "تعداد سوال"),
    ],
)
async def test_button_click_explains_expected_input_for_pending_tool(monkeypatch, state, expected):
    monkeypatch.setattr(app.membership, "_get_membership_status", AsyncMock(return_value="member"))
    message = SimpleNamespace(text="سلام", reply_text=AsyncMock())
    update = SimpleNamespace(message=message, effective_user=SimpleNamespace(id=4242))
    context = SimpleNamespace(user_data={state: True})

    await app.button_click(update, context)

    message.reply_text.assert_awaited_once()
    assert expected in message.reply_text.await_args.args[0]
    assert "/cancel" in message.reply_text.await_args.args[0]


@pytest.mark.asyncio
async def test_describe_update_redacts_private_message_text():
    secret_text = "اطلاعات خصوصی کاربر که نباید در گزارش خطا بیاید"
    update = Update(
        update_id=101,
        message=SimpleNamespace(
            text=secret_text, photo=None, voice=None, audio=None, document=None, video=None,
        ),
    )

    label = await app._describe_update(update)

    assert label == "message:text"
    assert secret_text not in label


@pytest.mark.asyncio
async def test_describe_update_redacts_callback_payload():
    secret_payload = "admin_action:private-value"
    update = Update(
        update_id=102,
        callback_query=SimpleNamespace(data=secret_payload),
    )

    label = await app._describe_update(update)

    assert label == "callback_query"
    assert secret_payload not in label


@pytest.mark.asyncio
async def test_equipment_callback_route_runs_before_global_ack(monkeypatch):
    monkeypatch.setattr(
        app.membership, "_get_membership_status", AsyncMock(return_value="member"),
    )
    query = SimpleNamespace(
        data="xray:structure:imaging_devices", answer=AsyncMock(),
    )
    route = AsyncMock(return_value=True)
    monkeypatch.setattr(app.equipment_callbacks, "route", route)
    update = SimpleNamespace(
        callback_query=query, effective_user=SimpleNamespace(id=4242),
    )
    context = SimpleNamespace(user_data={})

    await app.callback_handler(update, context)

    route.assert_awaited_once_with(update, context, query.data)
    query.answer.assert_not_awaited()


@pytest.mark.asyncio
async def test_equipment_callback_unexpected_exception_is_shown_to_user(monkeypatch):
    monkeypatch.setattr(
        app.membership, "_get_membership_status", AsyncMock(return_value="member"),
    )
    query = SimpleNamespace(
        data="xray:structure:imaging_devices", answer=AsyncMock(),
        message=SimpleNamespace(chat_id=111),
    )
    route = AsyncMock(side_effect=RuntimeError("database unavailable"))
    monkeypatch.setattr(app.equipment_callbacks, "route", route)
    update = SimpleNamespace(
        callback_query=query, effective_user=SimpleNamespace(id=4242),
        effective_chat=SimpleNamespace(id=111),
    )
    context = SimpleNamespace(user_data={}, bot=SimpleNamespace(send_message=AsyncMock()))

    await app.callback_handler(update, context)

    query.answer.assert_awaited_once()
    assert query.answer.await_args.kwargs["show_alert"] is True
    assert "دوباره تلاش کنید" in query.answer.await_args.args[0]



@pytest.mark.asyncio
async def test_post_init_continues_when_maintenance_schema_setup_fails(monkeypatch):
    monkeypatch.setattr(app, "setup_users_database", AsyncMock())
    monkeypatch.setattr(
        app, "setup_maintenance_tables",
        AsyncMock(side_effect=RuntimeError("equipment database unavailable")),
    )
    monkeypatch.setattr(app.admin_utils, "load_dynamic_admins", AsyncMock())
    monkeypatch.setattr(app.config, "BACKUP_ENABLED", False)
    monkeypatch.setattr(app.config, "EQUIPMENT_BACKUP_ENABLED", False)
    monkeypatch.setattr(app.config, "EQUIPMENT_MONTHLY_BACKUP_ENABLED", False)
    report = AsyncMock()
    monkeypatch.setattr(app.error_reporting, "report_service_issue", report)

    run_daily_mock = Mock()
    fake_application = SimpleNamespace(
        job_queue=SimpleNamespace(run_daily=run_daily_mock),
        bot=object(),
    )

    await app._post_init(fake_application)

    app.admin_utils.load_dynamic_admins.assert_awaited_once()
    report.assert_awaited_once()
    assert admin.send_daily_summary in [call.args[0] for call in run_daily_mock.call_args_list]



@pytest.mark.asyncio
async def test_post_init_schedules_periodic_equipment_audit_replay(monkeypatch):
    monkeypatch.setattr(app, "setup_users_database", AsyncMock())
    monkeypatch.setattr(app, "setup_maintenance_tables", AsyncMock())
    monkeypatch.setattr(app.admin_utils, "load_dynamic_admins", AsyncMock())
    monkeypatch.setattr(app.config, "BACKUP_ENABLED", False)
    monkeypatch.setattr(app.config, "EQUIPMENT_BACKUP_ENABLED", False)
    monkeypatch.setattr(app.config, "EQUIPMENT_MONTHLY_BACKUP_ENABLED", False)

    run_daily_mock = Mock()
    run_repeating_mock = Mock()
    fake_application = SimpleNamespace(
        job_queue=SimpleNamespace(
            run_daily=run_daily_mock,
            run_repeating=run_repeating_mock,
        )
    )

    await app._post_init(fake_application)

    calls = {call.kwargs["name"]: call for call in run_repeating_mock.call_args_list}
    assert calls["equipment_admin_audit_outbox"].args[0] is app._flush_admin_audit_outbox_job
    assert calls["equipment_admin_audit_outbox"].kwargs["interval"] == 300
    assert calls["equipment_admin_audit_outbox"].kwargs["first"] == 300

    assert calls["system_health_monitor"].args[0] is app.system_health.run_system_health_check
    assert calls["system_health_monitor"].kwargs["interval"] == 6 * 60 * 60
    assert calls["system_health_monitor"].kwargs["first"] == 60



@pytest.mark.asyncio
async def test_quiz_count_callback_owns_acknowledgement_before_generic_route(monkeypatch):
    monkeypatch.setattr(
        app.membership, "_get_membership_status", AsyncMock(return_value="member"),
    )
    query = SimpleNamespace(data="quiz_count:5", answer=AsyncMock())
    update = SimpleNamespace(
        callback_query=query,
        effective_user=SimpleNamespace(id=4242),
        effective_chat=SimpleNamespace(id=4242),
    )
    context = SimpleNamespace(user_data={"awaiting_quiz_count": True})
    quiz_handler = AsyncMock()
    monkeypatch.setattr(app.quiz, "handle_quiz_count_callback", quiz_handler)

    await app.callback_handler(update, context)

    quiz_handler.assert_awaited_once_with(update, context, "quiz_count:5")
    query.answer.assert_not_awaited()



@pytest.mark.asyncio
async def test_admin_menu_callback_owns_acknowledgement(monkeypatch):
    monkeypatch.setattr(
        app.membership, "_get_membership_status", AsyncMock(return_value="member"),
    )
    query = SimpleNamespace(data="admin_menu:stats", answer=AsyncMock())
    update = SimpleNamespace(
        callback_query=query,
        effective_user=SimpleNamespace(id=42),
        effective_chat=SimpleNamespace(id=42),
    )
    context = SimpleNamespace(user_data={})
    handler = AsyncMock()
    monkeypatch.setattr(app.admin, "handle_admin_menu_callback", handler)

    await app.callback_handler(update, context)

    handler.assert_awaited_once_with(update, context)
    query.answer.assert_not_awaited()


@pytest.mark.asyncio
async def test_membership_callback_owns_acknowledgement(monkeypatch):
    monkeypatch.setattr(
        app.membership, "_get_membership_status", AsyncMock(return_value="member"),
    )
    query = SimpleNamespace(data="check_membership", answer=AsyncMock())
    update = SimpleNamespace(
        callback_query=query,
        effective_user=SimpleNamespace(id=42),
        effective_chat=SimpleNamespace(id=42),
    )
    context = SimpleNamespace(user_data={})
    handler = AsyncMock()
    monkeypatch.setattr(app.membership, "check_membership", handler)

    await app.callback_handler(update, context)

    handler.assert_awaited_once_with(update, context)
    query.answer.assert_not_awaited()


@pytest.mark.asyncio
async def test_welcome_toggle_callback_owns_acknowledgement(monkeypatch):
    monkeypatch.setattr(
        app.membership, "_get_membership_status", AsyncMock(return_value="member"),
    )
    query = SimpleNamespace(data="admin_settings_welcome_toggle", answer=AsyncMock())
    update = SimpleNamespace(
        callback_query=query,
        effective_user=SimpleNamespace(id=42),
        effective_chat=SimpleNamespace(id=42),
    )
    context = SimpleNamespace(user_data={})
    handler = AsyncMock()
    monkeypatch.setattr(app.welcome, "handle_settings_toggle", handler)

    await app.callback_handler(update, context)

    handler.assert_awaited_once_with(update, context)
    query.answer.assert_not_awaited()


@pytest.mark.asyncio
async def test_unknown_callback_is_answered_exactly_once(monkeypatch):
    monkeypatch.setattr(
        app.membership, "_get_membership_status", AsyncMock(return_value="member"),
    )
    query = SimpleNamespace(data="unknown_callback", answer=AsyncMock())
    update = SimpleNamespace(
        callback_query=query,
        effective_user=SimpleNamespace(id=42),
        effective_chat=SimpleNamespace(id=42),
    )
    context = SimpleNamespace(user_data={})

    await app.callback_handler(update, context)

    query.answer.assert_awaited_once_with(
        "این بخش هنوز آماده نشده است.",
        show_alert=True,
    )



@pytest.mark.asyncio
async def test_post_init_schedules_monthly_equipment_backup_job(monkeypatch):
    monkeypatch.setattr(app, "setup_users_database", AsyncMock())
    monkeypatch.setattr(app, "setup_maintenance_tables", AsyncMock())
    monkeypatch.setattr(app.admin_utils, "load_dynamic_admins", AsyncMock())
    monkeypatch.setattr(app.config, "EQUIPMENT_MONTHLY_BACKUP_ENABLED", True)
    monkeypatch.setattr(app.config, "EQUIPMENT_MONTHLY_BACKUP_DAY", 1)
    monkeypatch.setattr(app.config, "EQUIPMENT_MONTHLY_BACKUP_HOUR", 4)

    run_monthly_mock = Mock()
    fake_application = SimpleNamespace(
        job_queue=SimpleNamespace(
            run_daily=Mock(),
            run_monthly=run_monthly_mock,
        )
    )
    await app._post_init(fake_application)

    run_monthly_mock.assert_called_once()
    call = run_monthly_mock.call_args
    assert call.args[0] is app.db_backup.run_monthly_equipment_backup
    assert call.kwargs["day"] == 1
    assert call.kwargs["when"].hour == 4
    assert call.kwargs["when"].minute == 0
    assert str(call.kwargs["when"].tzinfo) == "Asia/Tehran"
    assert call.kwargs["name"] == "monthly_equipment_backup"
