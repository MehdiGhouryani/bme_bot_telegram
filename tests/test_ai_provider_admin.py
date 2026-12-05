from __future__ import annotations

import base64
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio

from bme_bot import config
from bme_bot.db import (
    ai_model_repository,
    ai_provider_repository,
    ai_route_repository,
    app_connection,
)
from bme_bot.db.ai_registry_schema import setup_ai_registry_tables
from bme_bot.db.app_connection import setup_users_database
from bme_bot.handlers import ai_provider_admin


@pytest_asyncio.fixture
async def registry_db(tmp_path, monkeypatch):
    db_path = tmp_path / "ai_provider_admin.db"
    monkeypatch.setattr(config, "USERS_DB_PATH", str(db_path))
    await setup_users_database()
    await setup_ai_registry_tables()
    monkeypatch.setattr(config, "MAIN_ADMIN_CHAT_ID", "999")
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["999"])
    monkeypatch.setattr(ai_provider_admin, "is_main_admin", lambda user_id: str(user_id) == "999")
    monkeypatch.setenv("AI_CREDENTIALS_ACTIVE_KEY_VERSION", "v1")
    monkeypatch.setenv(
        "AI_CREDENTIALS_MASTER_KEY_V1",
        base64.b64encode(bytes(range(32))).decode("ascii"),
    )
    return db_path


def _callback(data: str, user_id: int = 999, chat_type: str = "private"):
    query_message = SimpleNamespace(
        chat=SimpleNamespace(type=chat_type),
        reply_text=AsyncMock(),
    )
    query = SimpleNamespace(
        data=data,
        answer=AsyncMock(),
        edit_message_text=AsyncMock(),
        message=query_message,
    )
    update = SimpleNamespace(
        callback_query=query,
        effective_user=SimpleNamespace(id=user_id),
        effective_chat=SimpleNamespace(type=chat_type, id=user_id),
    )
    return update, query


def _text_update(value: str, user_id: int = 999):
    message = SimpleNamespace(text=value, reply_text=AsyncMock())
    update = SimpleNamespace(
        message=message,
        effective_user=SimpleNamespace(id=user_id),
        effective_chat=SimpleNamespace(type="private", id=user_id),
    )
    return update, message


async def _provider(name: str = "Test Provider"):
    return await ai_provider_repository.create_provider(
        display_name=name,
        provider_kind="openai",
        protocol="openai_compatible",
        api_base="https://api.example.test/v1",
        created_by=999,
    )


@pytest.mark.asyncio
async def test_registry_entry_is_main_admin_only():
    update, query = _callback("admin_menu:api", user_id=111)

    await ai_provider_admin.open_registry(update, SimpleNamespace(user_data={}))

    query.answer.assert_awaited_once_with(ai_provider_admin._DENIED, show_alert=True)
    query.edit_message_text.assert_not_awaited()


@pytest.mark.asyncio
async def test_provider_create_flow_saves_disabled_provider(registry_db):
    context = SimpleNamespace(user_data={})
    update, query = _callback("ai_admin:provider:add")
    await ai_provider_admin.handle_callback(update, context, query.data)
    assert context.user_data["ai_admin_flow"] == {
        "kind": "provider_create",
        "step": "name",
    }

    text_update, message = _text_update("My OpenAI")
    assert await ai_provider_admin.handle_text_input(text_update, context) is True
    assert context.user_data["ai_admin_flow"]["step"] == "kind"
    markup = message.reply_text.await_args.kwargs["reply_markup"]
    kind_callbacks = [
        button.callback_data
        for row in markup.inline_keyboard
        for button in row
    ]
    assert "ai_admin:provider_kind:openai" in kind_callbacks

    update, query = _callback("ai_admin:provider_kind:openai")
    await ai_provider_admin.handle_callback(update, context, query.data)
    assert context.user_data["ai_admin_flow"]["provider_kind"] == "openai"
    assert context.user_data["ai_admin_flow"]["step"] == "protocol"

    update, query = _callback("ai_admin:provider_protocol:openai_compatible")
    await ai_provider_admin.handle_callback(update, context, query.data)
    assert context.user_data["ai_admin_flow"]["step"] == "api_base"

    text_update, message = _text_update("https://api.example.test/v1")
    assert await ai_provider_admin.handle_text_input(text_update, context) is True
    assert "ai_admin_flow" not in context.user_data

    providers = await ai_provider_repository.list_providers()
    assert len(providers) == 1
    assert providers[0]["display_name"] == "My OpenAI"
    assert providers[0]["provider_kind"] == "openai"
    assert providers[0]["protocol"] == "openai_compatible"
    assert providers[0]["enabled"] is False
    assert providers[0]["secret_fingerprint"] is None


@pytest.mark.asyncio
async def test_model_create_flow_uses_safe_disabled_defaults(registry_db):
    provider = await _provider()
    context = SimpleNamespace(user_data={
        "ai_admin_flow": {
            "kind": "model_create",
            "step": "external_id",
            "provider_id": provider["id"],
        }
    })

    update, message = _text_update("gpt-example")
    assert await ai_provider_admin.handle_text_input(update, context) is True
    assert context.user_data["ai_admin_flow"]["step"] == "display_name"

    update, message = _text_update("GPT Example")
    assert await ai_provider_admin.handle_text_input(update, context) is True
    assert "ai_admin_flow" not in context.user_data

    models = await ai_model_repository.list_models(provider_id=provider["id"])
    assert len(models) == 1
    assert models[0]["external_model_id"] == "gpt-example"
    assert models[0]["display_name"] == "GPT Example"
    assert models[0]["enabled"] is False
    assert models[0]["supports_chat"] is True
    assert models[0]["supports_vision"] is False
    assert models[0]["supports_audio_input"] is False


@pytest.mark.asyncio
async def test_non_main_admin_cannot_use_an_active_text_flow():
    context = SimpleNamespace(user_data={
        "ai_admin_flow": {"kind": "provider_create", "step": "name"},
    })
    update, message = _text_update("Should not be saved", user_id=111)

    assert await ai_provider_admin.handle_text_input(update, context) is True
    assert "ai_admin_flow" not in context.user_data
    message.reply_text.assert_awaited_once_with(ai_provider_admin._DENIED)


@pytest.mark.asyncio
async def test_provider_cannot_be_enabled_without_authenticated_credential(registry_db):
    provider = await _provider()
    update, query = _callback(f"ai_admin:provider:toggle:{provider['id']}")

    await ai_provider_admin.handle_callback(update, SimpleNamespace(user_data={}), query.data)

    stored = await ai_provider_repository.get_provider(provider["id"])
    assert stored["enabled"] is False
    assert "ابتدا کلید معتبر" in query.edit_message_text.await_args.args[0]


@pytest.mark.asyncio
async def test_route_priority_can_be_reordered_and_is_persisted(registry_db):
    first_provider = await _provider("First")
    second_provider = await _provider("Second")
    first_model = await ai_model_repository.create_model(
        first_provider["id"], external_model_id="model-1", display_name="Model 1",
    )
    second_model = await ai_model_repository.create_model(
        second_provider["id"], external_model_id="model-2", display_name="Model 2",
    )
    await ai_route_repository.replace_route_models("general", [
        {"model_id": first_model["id"], "priority": 0, "enabled": True},
        {"model_id": second_model["id"], "priority": 1, "enabled": True},
    ])

    callback = f"ai_admin:route:move:general:{first_model['id']}:d"
    update, query = _callback(callback)
    await ai_provider_admin.handle_callback(update, SimpleNamespace(user_data={}), callback)

    ordered = await ai_route_repository.list_route_models("general")
    assert [item["model_id"] for item in ordered] == [
        second_model["id"], first_model["id"],
    ]
    assert [item["priority"] for item in ordered] == [0, 1]


@pytest.mark.asyncio
async def test_secret_link_is_only_sent_to_private_main_admin_chat(registry_db, monkeypatch):
    provider = await _provider()
    monkeypatch.setattr(config, "AI_SECRET_INTAKE_ENABLED", True)
    monkeypatch.setattr(config, "AI_SECRET_INTAKE_PUBLIC_URL", "https://secrets.example.test")
    create_session = AsyncMock(return_value="A" * 43)
    monkeypatch.setattr(ai_provider_admin.ai_secret_intake, "create_secret_intake_session", create_session)
    monkeypatch.setattr(ai_provider_admin, "build_secret_intake_url", lambda *_: "https://secrets.example.test/ai-secret/setup#one-time-token")

    callback = f"ai_admin:provider:key:{provider['id']}"
    update, query = _callback(callback, user_id=999, chat_type="private")
    await ai_provider_admin.handle_callback(update, SimpleNamespace(user_data={}), callback)

    create_session.assert_awaited_once_with(provider["id"], created_by=999)
    sent = query.message.reply_text.await_args.args[0]
    assert "https://secrets.example.test/ai-secret/setup#one-time-token" in sent


@pytest.mark.asyncio
async def test_secret_link_is_not_issued_from_group_chat(registry_db, monkeypatch):
    provider = await _provider()
    monkeypatch.setattr(config, "AI_SECRET_INTAKE_ENABLED", True)
    monkeypatch.setattr(config, "AI_SECRET_INTAKE_PUBLIC_URL", "https://secrets.example.test")
    create_session = AsyncMock(return_value="A" * 43)
    monkeypatch.setattr(ai_provider_admin.ai_secret_intake, "create_secret_intake_session", create_session)

    callback = f"ai_admin:provider:key:{provider['id']}"
    update, query = _callback(callback, user_id=999, chat_type="group")
    await ai_provider_admin.handle_callback(update, SimpleNamespace(user_data={}), callback)

    create_session.assert_not_awaited()
    query.message.reply_text.assert_not_awaited()
    assert "گفت‌وگوی خصوصی" in query.edit_message_text.await_args.args[0]


@pytest.mark.parametrize("value", [
    "http://api.example.test/v1",
    "https://localhost/v1",
    "https://127.0.0.1/v1",
    "https://10.0.0.4/v1",
    "https://api.example.test/v1?token=x",
])
def test_api_base_validation_rejects_non_https_or_internal_targets(value):
    with pytest.raises(ValueError):
        ai_provider_admin._validate_api_base(value)


def test_api_base_validation_accepts_public_https_target():
    assert ai_provider_admin._validate_api_base(
        "https://api.example.test/v1",
    ) == "https://api.example.test/v1"


@pytest.mark.asyncio
async def test_route_and_model_keyboards_keep_callback_data_within_telegram_limit(registry_db):
    provider = await _provider("Callback Length")
    model = await ai_model_repository.create_model(
        provider["id"], external_model_id="model-callback", display_name="Callback Model",
    )
    available_model = await ai_model_repository.create_model(
        provider["id"], external_model_id="model-available", display_name="Available Model",
    )
    route = await ai_route_repository.get_route("general")
    await ai_route_repository.replace_route_models("general", [
        {"model_id": model["id"], "priority": 0, "enabled": True},
    ])
    route_items = await ai_route_repository.list_route_models("general")
    route_markup = ai_provider_admin._route_markup(route, route_items)

    item_update, _ = _callback(f"ai_admin:route:item:general:{model['id']}")
    await ai_provider_admin._show_route_item(
        item_update.callback_query, "general", model["id"],
    )
    item_markup = item_update.callback_query.edit_message_text.await_args.kwargs["reply_markup"]

    callback_update, _ = _callback("ai_admin:route:add:general")
    await ai_provider_admin._show_route_add_models(
        callback_update.callback_query, "general",
    )
    add_markup = callback_update.callback_query.edit_message_text.await_args.kwargs["reply_markup"]

    model_markup = ai_provider_admin._model_markup(model)
    confirmation_update, _ = _callback(f"ai_admin:model:test:{model['id']}")
    await ai_provider_admin._show_connection_test_confirmation(
        confirmation_update.callback_query, model["id"],
    )
    confirmation_markup = confirmation_update.callback_query.edit_message_text.await_args.kwargs["reply_markup"]

    all_buttons = [
        button
        for markup in (route_markup, item_markup, add_markup, model_markup, confirmation_markup)
        for row in markup.inline_keyboard
        for button in row
    ]
    assert all(
        button.callback_data is None or len(button.callback_data.encode("utf-8")) <= 64
        for button in all_buttons
    )


@pytest.mark.asyncio
async def test_model_connection_test_requires_explicit_confirmation(registry_db, monkeypatch):
    provider = await _provider("Connection Confirmation")
    model = await ai_model_repository.create_model(
        provider["id"], external_model_id="model-test", display_name="Test Model",
    )
    run_test = AsyncMock(return_value={
        "status": "success",
        "latency_ms": 123,
        "error_category": None,
    })
    monkeypatch.setattr(
        ai_provider_admin.ai_provider_connection_test,
        "run_model_connection_test",
        run_test,
    )

    callback = f"ai_admin:model:test:{model['id']}"
    update, query = _callback(callback)
    await ai_provider_admin.handle_callback(update, SimpleNamespace(user_data={}), callback)

    run_test.assert_not_awaited()
    confirmation_text = query.edit_message_text.await_args.args[0]
    assert "هزینه" in confirmation_text
    assert "اطلاعاتی از کاربران" in confirmation_text
    markup = query.edit_message_text.await_args.kwargs["reply_markup"]
    confirm_callback = next(
        button.callback_data
        for row in markup.inline_keyboard
        for button in row
        if button.callback_data and "test_confirm" in button.callback_data
    )
    assert confirm_callback == f"ai_admin:model:test_confirm:{model['id']}"

    update, query = _callback(confirm_callback)
    await ai_provider_admin.handle_callback(
        update, SimpleNamespace(user_data={}), confirm_callback,
    )

    run_test.assert_awaited_once_with(model["id"], initiated_by=999)
    assert "اتصال موفق" in query.edit_message_text.await_args.args[0]


@pytest.mark.asyncio
async def test_non_main_admin_cannot_confirm_provider_connection_test(registry_db, monkeypatch):
    provider = await _provider("Denied Connection Test")
    model = await ai_model_repository.create_model(
        provider["id"], external_model_id="model-denied", display_name="Denied Model",
    )
    run_test = AsyncMock()
    monkeypatch.setattr(
        ai_provider_admin.ai_provider_connection_test,
        "run_model_connection_test",
        run_test,
    )

    callback = f"ai_admin:model:test_confirm:{model['id']}"
    update, query = _callback(callback, user_id=111)
    await ai_provider_admin.handle_callback(
        update, SimpleNamespace(user_data={}), callback,
    )

    run_test.assert_not_awaited()
    query.answer.assert_awaited_once_with(ai_provider_admin._DENIED, show_alert=True)




@pytest.mark.asyncio
async def test_vision_route_add_model_picker_accepts_vision_only_models(registry_db):
    provider = await _provider("Vision Route")
    vision_model = await ai_model_repository.create_model(
        provider["id"],
        external_model_id="vision-id",
        display_name="Vision Only",
        supports_chat=False,
        supports_vision=True,
    )
    chat_model = await ai_model_repository.create_model(
        provider["id"],
        external_model_id="chat-id",
        display_name="Chat Only",
        supports_chat=True,
        supports_vision=False,
    )

    update, query = _callback("ai_admin:route:add:vision")
    await ai_provider_admin._show_route_add_models(query, "vision")
    markup = query.edit_message_text.await_args.kwargs["reply_markup"]
    callbacks = [
        button.callback_data
        for row in markup.inline_keyboard
        for button in row
    ]

    assert f"ai_admin:route:addmodel:vision:{vision_model['id']}" in callbacks
    assert f"ai_admin:route:addmodel:vision:{chat_model['id']}" not in callbacks


@pytest.mark.asyncio
async def test_vision_route_rejects_chat_only_models(registry_db):
    provider = await _provider("Vision Route Guard")
    chat_model = await ai_model_repository.create_model(
        provider["id"],
        external_model_id="chat-only",
        display_name="Chat Only",
        supports_chat=True,
        supports_vision=False,
    )

    update, query = _callback("ai_admin:route:addmodel:vision:" + chat_model["id"])
    await ai_provider_admin._route_mutate(
        query,
        "vision",
        action="add",
        model_id=chat_model["id"],
    )

    route_items = await ai_route_repository.list_route_models("vision")
    assert route_items == []
    assert "قابلیت Vision" in query.edit_message_text.await_args.args[0]





@pytest.mark.asyncio
async def test_audio_route_add_model_picker_accepts_audio_only_models(registry_db):
    provider = await _provider("Audio Route")
    audio_model = await ai_model_repository.create_model(
        provider["id"],
        external_model_id="audio-id",
        display_name="Audio Only",
        supports_chat=False,
        supports_audio_input=True,
    )
    chat_model = await ai_model_repository.create_model(
        provider["id"],
        external_model_id="chat-id",
        display_name="Chat Only",
        supports_chat=True,
        supports_audio_input=False,
    )

    update, query = _callback("ai_admin:route:add:audio")
    await ai_provider_admin._show_route_add_models(query, "audio")
    markup = query.edit_message_text.await_args.kwargs["reply_markup"]
    callbacks = [
        button.callback_data
        for row in markup.inline_keyboard
        for button in row
    ]

    assert f"ai_admin:route:addmodel:audio:{audio_model['id']}" in callbacks
    assert f"ai_admin:route:addmodel:audio:{chat_model['id']}" not in callbacks


@pytest.mark.asyncio
async def test_audio_route_rejects_models_without_audio_capability(registry_db):
    provider = await _provider("Audio Route Guard")
    chat_model = await ai_model_repository.create_model(
        provider["id"],
        external_model_id="chat-only",
        display_name="Chat Only",
        supports_chat=True,
        supports_audio_input=False,
    )

    callback = f"ai_admin:route:addmodel:audio:{chat_model['id']}"
    update, query = _callback(callback)
    await ai_provider_admin._route_mutate(
        query,
        "audio",
        action="add",
        model_id=chat_model["id"],
    )

    route_items = await ai_route_repository.list_route_models("audio")
    assert route_items == []
    assert "قابلیت Audio" in query.edit_message_text.await_args.args[0]





@pytest.mark.asyncio
async def test_audio_route_readiness_requires_a_supported_transcription_adapter(registry_db):
    from bme_bot.services import ai_secret_store

    provider = await ai_provider_repository.create_provider(
        display_name="Unsupported Audio Adapter",
        provider_kind="gemini",
        protocol="litellm",
        api_base=None,
        created_by=999,
    )
    await ai_secret_store.store_provider_credential(
        provider["id"], "unsupported-audio-secret", updated_by=999,
    )
    assert await ai_provider_repository.set_provider_enabled(
        provider["id"], True, updated_by=999,
    )
    model = await ai_model_repository.create_model(
        provider["id"],
        external_model_id="audio-capable-chat-model",
        display_name="Audio capability but no STT adapter",
        supports_chat=False,
        supports_audio_input=True,
    )
    assert await ai_model_repository.set_model_enabled(model["id"], True)
    await ai_route_repository.replace_route_models("audio", [
        {"model_id": model["id"], "priority": 0, "enabled": True},
    ])

    route = await ai_route_repository.get_route("audio")
    items = await ai_route_repository.list_route_models("audio")
    markup = ai_provider_admin._route_markup(route, items)
    label = markup.inline_keyboard[3][0].text

    assert "غیرفعال/ناسازگار" in label


@pytest.mark.asyncio
async def test_audio_route_readiness_accepts_deepgram_litellm_adapter(registry_db):
    from bme_bot.services import ai_secret_store

    provider = await ai_provider_repository.create_provider(
        display_name="Deepgram Audio Adapter",
        provider_kind="deepgram",
        protocol="litellm",
        api_base=None,
        created_by=999,
    )
    await ai_secret_store.store_provider_credential(
        provider["id"], "deepgram-audio-secret", updated_by=999,
    )
    assert await ai_provider_repository.set_provider_enabled(
        provider["id"], True, updated_by=999,
    )
    model = await ai_model_repository.create_model(
        provider["id"],
        external_model_id="nova-3",
        display_name="Deepgram Nova",
        supports_chat=False,
        supports_audio_input=True,
    )
    assert await ai_model_repository.set_model_enabled(model["id"], True)
    await ai_route_repository.replace_route_models("audio", [
        {"model_id": model["id"], "priority": 0, "enabled": True},
    ])

    route = await ai_route_repository.get_route("audio")
    items = await ai_route_repository.list_route_models("audio")
    markup = ai_provider_admin._route_markup(route, items)
    label = markup.inline_keyboard[3][0].text

    assert "آماده" in label
    assert "غیرفعال/ناسازگار" not in label


