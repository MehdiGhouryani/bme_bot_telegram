"""Main-admin UI for AI providers, models, routes, and secure key intake.

No credential value is accepted by Telegram. The only key-management action
creates a short-lived HTTPS intake link; the browser form sends the secret
directly to the encrypted Secret Store.
"""

from __future__ import annotations

import ipaddress
import logging
from urllib.parse import urlsplit

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatType

from .. import config
from ..db import (
    admin_actions_repository,
    ai_model_repository,
    ai_provider_repository,
    ai_route_repository,
)
from ..services import ai_secret_intake, ai_provider_connection_test, ai_runtime_router
from ..services.ai_secret_intake_web import build_secret_intake_url
from ..services.ai_secret_store import SecretStoreError
from ..utils.admin import is_main_admin


logger = logging.getLogger(__name__)

_DENIED = "فقط ادمین اصلی اجازهٔ مدیریت Providerها و Modelها را دارد."
_ROUTE_LABELS = {
    "general": "پرسش عمومی",
    "quiz": "کوییز",
    "jozve": "جزوه‌ساز",
    "vision": "OCR / Vision",
    "audio": "STT / Audio",
}
_PROVIDER_KINDS = (
    ("OpenAI", "openai"),
    ("Google Gemini", "gemini"),
    ("Anthropic", "anthropic"),
    ("OpenRouter", "openrouter"),
    ("Groq", "groq"),
    ("Deepgram", "deepgram"),
    ("Mistral", "mistral"),
    ("سازگار سفارشی", "custom"),
)
_PROTOCOLS = (
    ("OpenAI-compatible", "openai_compatible"),
    ("LiteLLM", "litellm"),
)
_TIMEOUTS = (60, 120, 240, 480, 900)


def _is_main_admin(update: Update) -> bool:
    user = update.effective_user
    return bool(user and is_main_admin(user.id))


def _status(value: bool) -> str:
    return "✅ فعال" if value else "⏸ غیرفعال"


def _route_capability_field(route_key: str) -> str:
    return {"vision": "supports_vision", "audio": "supports_audio_input"}.get(route_key, "supports_chat")


def _provider_has_secret(provider: dict) -> bool:
    # Fingerprint is deliberately never displayed or returned to the user.
    return bool(provider.get("secret_fingerprint"))


def _back_button(callback: str = "ai_admin:home") -> list[InlineKeyboardButton]:
    return [InlineKeyboardButton("🔙 بازگشت", callback_data=callback)]


def _home_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔌 Providerها", callback_data="ai_admin:providers")],
        [InlineKeyboardButton("🧭 Routeها و اولویت مدل‌ها", callback_data="ai_admin:routes")],
        _back_button("admin_menu:services"),
    ])


async def open_registry(update: Update, context) -> None:
    query = update.callback_query
    if not _is_main_admin(update):
        await query.answer(_DENIED, show_alert=True)
        return
    await query.answer()
    await query.edit_message_text(
        "🔌 مدیریت Provider و Model\n\n"
        "ابتدا Provider اتصال را تعریف کنید، کلید آن را از فرم امن ثبت کنید، "
        "سپس Modelها و Routeها را تنظیم کنید.",
        reply_markup=_home_markup(),
    )


def _provider_list_markup(providers: list[dict]) -> InlineKeyboardMarkup:
    rows = []
    for provider in providers[:20]:
        key_state = "🔑" if _provider_has_secret(provider) else "⚠️"
        state = "🟢" if provider["enabled"] else "⚪️"
        rows.append([InlineKeyboardButton(
            f"{state} {key_state} {provider['display_name'][:45]}",
            callback_data=f"ai_admin:provider:view:{provider['id']}",
        )])
    rows.append([InlineKeyboardButton("➕ افزودن Provider", callback_data="ai_admin:provider:add")])
    rows.append(_back_button("ai_admin:home"))
    return InlineKeyboardMarkup(rows)


async def _show_providers(query) -> None:
    providers = await ai_provider_repository.list_providers()
    if not providers:
        message = "هنوز Providerی ثبت نشده است.\nبرای شروع، یک Provider جدید بسازید."
    else:
        message = (
            f"🔌 Providerها ({len(providers)})\n\n"
            "🟢 فعال  ⚪️ غیرفعال  🔑 کلید ثبت‌شده  ⚠️ بدون کلید"
        )
    await query.edit_message_text(message, reply_markup=_provider_list_markup(providers))


def _provider_markup(provider: dict) -> InlineKeyboardMarkup:
    provider_id = provider["id"]
    key_label = "🔑 ثبت/جایگزینی کلید" if _provider_has_secret(provider) else "🔐 ثبت کلید API"
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(key_label, callback_data=f"ai_admin:provider:key:{provider_id}")],
        [InlineKeyboardButton("📚 Modelها", callback_data=f"ai_admin:models:{provider_id}")],
        [InlineKeyboardButton("➕ افزودن Model", callback_data=f"ai_admin:model:add:{provider_id}")],
        [
            InlineKeyboardButton("✏️ نام", callback_data=f"ai_admin:provider:edit_name:{provider_id}"),
            InlineKeyboardButton("🌐 API Base", callback_data=f"ai_admin:provider:edit_base:{provider_id}"),
        ],
        [InlineKeyboardButton(
            "⏸ غیرفعال‌سازی" if provider["enabled"] else "✅ فعال‌سازی",
            callback_data=f"ai_admin:provider:toggle:{provider_id}",
        )],
        _back_button("ai_admin:providers"),
    ])


async def _show_provider(query, provider_id: str, notice: str | None = None) -> None:
    provider = await ai_provider_repository.get_provider(provider_id)
    if provider is None:
        await query.edit_message_text("Provider پیدا نشد.", reply_markup=_provider_list_markup(
            await ai_provider_repository.list_providers()
        ))
        return
    key_state = "ثبت شده" if _provider_has_secret(provider) else "ثبت نشده"
    api_base = provider["api_base"] or "تنظیم نشده"
    text = (
        f"🔌 {provider['display_name']}\n\n"
        f"نوع: {provider['provider_kind']}\n"
        f"Protocol: {provider['protocol']}\n"
        f"API Base: {api_base}\n"
        f"Credential: {key_state}\n"
        f"وضعیت: {_status(provider['enabled'])}"
    )
    if notice:
        text = f"{notice}\n\n{text}"
    await query.edit_message_text(text, reply_markup=_provider_markup(provider))


def _models_markup(models: list[dict], provider_id: str) -> InlineKeyboardMarkup:
    rows = []
    for model in models[:30]:
        state = "🟢" if model["enabled"] else "⚪️"
        rows.append([InlineKeyboardButton(
            f"{state} {model['display_name'][:42]}",
            callback_data=f"ai_admin:model:view:{model['id']}",
        )])
    rows.append([InlineKeyboardButton("➕ افزودن Model", callback_data=f"ai_admin:model:add:{provider_id}")])
    rows.append(_back_button(f"ai_admin:provider:view:{provider_id}"))
    return InlineKeyboardMarkup(rows)


async def _show_models(query, provider_id: str) -> None:
    provider = await ai_provider_repository.get_provider(provider_id)
    if provider is None:
        await query.edit_message_text("Provider پیدا نشد.", reply_markup=_home_markup())
        return
    models = await ai_model_repository.list_models(provider_id=provider_id)
    text = f"📚 Modelهای {provider['display_name']}\n\n"
    text += "هنوز مدلی ثبت نشده است." if not models else f"تعداد Modelها: {len(models)}"
    await query.edit_message_text(text, reply_markup=_models_markup(models, provider_id))


def _model_markup(model: dict) -> InlineKeyboardMarkup:
    model_id = model["id"]
    provider_id = model["provider_id"]
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(
            "⏸ غیرفعال‌سازی Model" if model["enabled"] else "✅ فعال‌سازی Model",
            callback_data=f"ai_admin:model:toggle:{model_id}",
        )],
        [InlineKeyboardButton(
            "🔎 تست اتصال",
            callback_data=f"ai_admin:model:test:{model_id}",
        )],
        [
            InlineKeyboardButton(
                f"Chat {'✅' if model['supports_chat'] else '❌'}",
                callback_data=f"ai_admin:model:cap:{model_id}:chat",
            ),
            InlineKeyboardButton(
                f"Vision {'✅' if model['supports_vision'] else '❌'}",
                callback_data=f"ai_admin:model:cap:{model_id}:vision",
            ),
        ],
        [InlineKeyboardButton(
            f"Audio / STT {'✅' if model['supports_audio_input'] else '❌'}",
            callback_data=f"ai_admin:model:cap:{model_id}:audio",
        )],
        [
            InlineKeyboardButton("✏️ نام نمایشی", callback_data=f"ai_admin:model:rename:{model_id}"),
            InlineKeyboardButton("🎯 سقف خروجی", callback_data=f"ai_admin:model:tokens:{model_id}"),
        ],
        _back_button(f"ai_admin:models:{provider_id}"),
    ])


async def _show_connection_test_confirmation(query, model_id: str) -> None:
    model = await ai_model_repository.get_model(model_id)
    if model is None:
        await query.edit_message_text("Model پیدا نشد.", reply_markup=_home_markup())
        return
    provider = await ai_provider_repository.get_provider(model["provider_id"])
    if provider is None:
        await query.edit_message_text("Provider این Model پیدا نشد.", reply_markup=_home_markup())
        return

    text = (
        "⚠️ تأیید آزمون واقعی اتصال\n\n"
        f"Provider: {provider['display_name']}\n"
        f"Model: {model['display_name']}\n\n"
        "با تأیید، فقط یک پیام آزمایشی ثابت و بسیار کوتاه به همین Model ارسال می‌شود.\n"
        "این درخواست ممکن است هزینهٔ اندکی از حساب Provider ایجاد کند.\n"
        "هیچ پیام، سؤال یا اطلاعاتی از کاربران ارسال نمی‌شود و سهمیهٔ کاربران هم مصرف نمی‌شود.\n"
        "وضعیت فعال/غیرفعال Provider، Model و Route تغییر نخواهد کرد.\n\n"
        "برای ادامه، آزمون را صریحاً تأیید کنید."
    )
    await query.edit_message_text(
        text,
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton(
                "✅ تأیید و اجرای تست",
                callback_data=f"ai_admin:model:test_confirm:{model_id}",
            )],
            _back_button(f"ai_admin:model:view:{model_id}"),
        ]),
    )


async def _show_model(query, model_id: str, notice: str | None = None) -> None:
    model = await ai_model_repository.get_model(model_id)
    if model is None:
        await query.edit_message_text("Model پیدا نشد.", reply_markup=_home_markup())
        return
    provider = await ai_provider_repository.get_provider(model["provider_id"])
    provider_name = provider["display_name"] if provider else "نامشخص"
    token_limit = model["max_output_tokens"] or "پیش‌فرض Provider"
    text = (
        f"🧠 {model['display_name']}\n\n"
        f"Provider: {provider_name}\n"
        f"Model ID: {model['external_model_id']}\n"
        f"وضعیت: {_status(model['enabled'])}\n"
        f"Chat: {'بله' if model['supports_chat'] else 'خیر'}\n"
        f"Vision: {'بله' if model['supports_vision'] else 'خیر'}\n"
        f"Audio input / Transcription: {'بله' if model['supports_audio_input'] else 'خیر'}\n"
        f"حداکثر خروجی: {token_limit}"
    )
    if notice:
        text = f"{notice}\n\n{text}"
    await query.edit_message_text(text, reply_markup=_model_markup(model))


async def _show_routes(query) -> None:
    routes = await ai_route_repository.list_routes()
    rows = []
    for route in routes:
        label = _ROUTE_LABELS.get(route["route_key"], route["route_key"])
        rows.append([InlineKeyboardButton(
            f"{label} · {_status(route['enabled'])}",
            callback_data=f"ai_admin:route:view:{route['route_key']}",
        )])
    rows.append(_back_button("ai_admin:home"))
    await query.edit_message_text(
        "🧭 Routeهای پاسخ‌گویی\nترتیب Modelها و fallback را از این بخش تنظیم کنید.",
        reply_markup=InlineKeyboardMarkup(rows),
    )


def _route_markup(route: dict, route_models: list[dict]) -> InlineKeyboardMarkup:
    key = route["route_key"]
    rows = [
        [InlineKeyboardButton(
            "⏸ غیرفعال‌سازی Route" if route["enabled"] else "✅ فعال‌سازی Route",
            callback_data=f"ai_admin:route:toggle:{key}",
        )],
        [InlineKeyboardButton(
            "خاموش‌کردن Legacy fallback" if route["include_legacy_fallback"] else "فعال‌کردن Legacy fallback",
            callback_data=f"ai_admin:route:fallback:{key}",
        )],
        [InlineKeyboardButton(
            f"⏱ Timeout: {route['timeout_seconds']} ثانیه",
            callback_data=f"ai_admin:route:timeout_menu:{key}",
        )],
    ]
    for item in route_models:
        state = "✅" if item["route_model_enabled"] else "⏸"
        capability_ready = item.get(_route_capability_field(key), False)
        adapter_ready = (
            key != "audio"
            or ai_runtime_router.supports_audio_transcription_adapter(
                item["protocol"], item["provider_kind"],
            )
        )
        readiness = (
            "آماده"
            if item["provider_enabled"] and item["model_enabled"]
            and capability_ready and adapter_ready
            else "غیرفعال/ناسازگار"
        )
        button_prefix = f"{item['priority'] + 1}. {state} "
        button_suffix = f" · {readiness}"
        model_label = f"{item['provider_display_name']} / {item['model_display_name']}"
        available_label_length = max(0, 60 - len(button_prefix) - len(button_suffix))
        button_label = f"{button_prefix}{model_label[:available_label_length]}{button_suffix}"
        rows.append([InlineKeyboardButton(
            button_label,
            callback_data=f"ai_admin:route:item:{key}:{item['model_id']}",
        )])
    rows.append([InlineKeyboardButton("➕ افزودن Model به Route", callback_data=f"ai_admin:route:add:{key}")])
    rows.append(_back_button("ai_admin:routes"))
    return InlineKeyboardMarkup(rows)


async def _show_route(query, route_key: str, notice: str | None = None) -> None:
    route = await ai_route_repository.get_route(route_key)
    if route is None:
        await query.edit_message_text(
            "Route پیدا نشد.",
            reply_markup=InlineKeyboardMarkup([_back_button("ai_admin:routes")]),
        )
        return
    items = await ai_route_repository.list_route_models(route_key)
    label = _ROUTE_LABELS.get(route_key, route_key)
    text = (
        f"🧭 Route: {label}\n\n"
        f"وضعیت: {_status(route['enabled'])}\n"
        f"Timeout: {route['timeout_seconds']} ثانیه\n"
        f"Legacy fallback: {'روشن' if route['include_legacy_fallback'] else 'خاموش'}\n"
        f"Modelهای متصل: {len(items)}"
    )
    if notice:
        text = f"{notice}\n\n{text}"
    await query.edit_message_text(text, reply_markup=_route_markup(route, items))


async def _show_route_timeout_menu(query, route_key: str) -> None:
    route = await ai_route_repository.get_route(route_key)
    if route is None:
        await _show_routes(query)
        return
    rows = [[InlineKeyboardButton(
        f"{seconds} ثانیه" + (" ✓" if seconds == route["timeout_seconds"] else ""),
        callback_data=f"ai_admin:route:timeout:{route_key}:{seconds}",
    )] for seconds in _TIMEOUTS]
    rows.append(_back_button(f"ai_admin:route:view:{route_key}"))
    await query.edit_message_text("Timeout این Route را انتخاب کنید:", reply_markup=InlineKeyboardMarkup(rows))


async def _show_route_add_models(query, route_key: str) -> None:
    assigned = {
        item["model_id"] for item in await ai_route_repository.list_route_models(route_key)
    }
    models = await ai_model_repository.list_models()
    rows = []
    for model in models:
        if model["id"] in assigned or not model[_route_capability_field(route_key)]:
            continue
        provider = await ai_provider_repository.get_provider(model["provider_id"])
        if provider is None:
            continue
        readiness = "🟢" if provider["enabled"] and model["enabled"] else "⚪️"
        rows.append([InlineKeyboardButton(
            f"{readiness} {provider['display_name']} / {model['display_name']}"[:60],
            callback_data=f"ai_admin:route:addmodel:{route_key}:{model['id']}",
        )])
        if len(rows) >= 25:
            break
    if not rows:
        rows.append([InlineKeyboardButton(
            "Model سازگار دیگری موجود نیست",
            callback_data=f"ai_admin:route:view:{route_key}",
        )])
    rows.append(_back_button(f"ai_admin:route:view:{route_key}"))
    await query.edit_message_text("Model موردنظر را به انتهای زنجیره اضافه کنید:", reply_markup=InlineKeyboardMarkup(rows))


async def _save_route_order(route_key: str, items: list[dict]) -> None:
    await ai_route_repository.replace_route_models(
        route_key,
        [
            {
                "model_id": item["model_id"],
                "priority": index,
                "enabled": item["route_model_enabled"],
            }
            for index, item in enumerate(items)
        ],
    )


async def _show_route_item(query, route_key: str, model_id: str) -> None:
    items = await ai_route_repository.list_route_models(route_key)
    index = next((i for i, item in enumerate(items) if item["model_id"] == model_id), None)
    if index is None:
        await _show_route(query, route_key, "این Model دیگر عضو Route نیست.")
        return
    item = items[index]
    rows = [
        [InlineKeyboardButton(
            "⏸ غیرفعال‌کردن در این Route" if item["route_model_enabled"] else "✅ فعال‌کردن در این Route",
            callback_data=f"ai_admin:route:itoggle:{route_key}:{model_id}",
        )],
        [
            InlineKeyboardButton("⬆️ بالاتر", callback_data=f"ai_admin:route:move:{route_key}:{model_id}:u"),
            InlineKeyboardButton("⬇️ پایین‌تر", callback_data=f"ai_admin:route:move:{route_key}:{model_id}:d"),
        ],
        [InlineKeyboardButton("➖ حذف از Route", callback_data=f"ai_admin:route:remove:{route_key}:{model_id}")],
        _back_button(f"ai_admin:route:view:{route_key}"),
    ]
    await query.edit_message_text(
        f"{index + 1}. {item['provider_display_name']} / {item['model_display_name']}\n"
        f"وضعیت عضویت در Route: {_status(item['route_model_enabled'])}\n"
        f"وضعیت Provider: {_status(item['provider_enabled'])}\n"
        f"وضعیت Model: {_status(item['model_enabled'])}\n"
        f"قابلیت لازم Route: {'بله' if item.get(_route_capability_field(route_key)) else 'خیر'}",
        reply_markup=InlineKeyboardMarkup(rows),
    )


async def _route_mutate(query, route_key: str, *, action: str, model_id: str | None = None) -> None:
    items = await ai_route_repository.list_route_models(route_key)
    if action == "add":
        if model_id is None or any(item["model_id"] == model_id for item in items):
            await _show_route(query, route_key, "Model از قبل متصل است یا شناسه معتبر نیست.")
            return
        model = await ai_model_repository.get_model(model_id)
        if model is None or not model[_route_capability_field(route_key)]:
            capability_label = {"vision": "Vision", "audio": "Audio"}.get(route_key, "Chat")
            await _show_route(query, route_key, f"فقط Modelهای دارای قابلیت {capability_label} به این Route افزوده می‌شوند.")
            return
        items.append({"model_id": model_id, "route_model_enabled": True})
    elif action == "remove":
        items = [item for item in items if item["model_id"] != model_id]
    elif action == "toggle":
        for item in items:
            if item["model_id"] == model_id:
                item["route_model_enabled"] = not item["route_model_enabled"]
                break
    elif action in {"up", "down"}:
        index = next((i for i, item in enumerate(items) if item["model_id"] == model_id), None)
        if index is not None:
            target = index - 1 if action == "up" else index + 1
            if 0 <= target < len(items):
                items[index], items[target] = items[target], items[index]
    await _save_route_order(route_key, items)
    await _show_route(query, route_key, "✅ تنظیمات Route ذخیره شد.")


async def _audit(admin_id: int, action: str, target: str) -> None:
    try:
        await admin_actions_repository.log_action(admin_id, action, target=target)
    except Exception as exc:
        # The state change has already committed. Do not log request data.
        logger.warning("AI admin audit write failed type=%s", type(exc).__name__)


async def _start_flow(update: Update, context, flow: dict, prompt: str) -> None:
    context.user_data["ai_admin_flow"] = flow
    await update.callback_query.edit_message_text(prompt + "\n\nبرای لغو، /cancel را بفرستید.")


async def handle_text_input(update: Update, context) -> bool:
    """Consume only text messages belonging to an active AI-admin input flow."""
    flow = context.user_data.get("ai_admin_flow")
    if not isinstance(flow, dict):
        return False
    if not update.effective_user or not is_main_admin(update.effective_user.id):
        context.user_data.pop("ai_admin_flow", None)
        await update.message.reply_text(_DENIED)
        return True

    value = update.message.text.strip()
    kind = flow.get("kind")
    step = flow.get("step")

    if value.lower() in {"/cancel", "cancel", "لغو"}:
        context.user_data.pop("ai_admin_flow", None)
        await update.message.reply_text("عملیات مدیریت AI لغو شد.", reply_markup=_home_markup())
        return True

    if kind == "provider_create" and step == "name":
        if not value or len(value) > 80:
            await update.message.reply_text("نام Provider باید بین ۱ تا ۸۰ کاراکتر باشد. دوباره وارد کنید.")
            return True
        flow["display_name"] = value
        flow["step"] = "kind"
        rows = [[InlineKeyboardButton(label, callback_data=f"ai_admin:provider_kind:{provider_kind}")]
                for label, provider_kind in _PROVIDER_KINDS]
        await update.message.reply_text("نوع Provider را انتخاب کنید:", reply_markup=InlineKeyboardMarkup(rows))
        return True

    if kind == "provider_create" and step == "api_base":
        api_base = value or "-"
        if api_base != "-":
            try:
                _validate_api_base(api_base)
            except ValueError as exc:
                await update.message.reply_text(f"{exc}\nدوباره وارد کنید یا برای خالی‌گذاشتن - بفرستید.")
                return True
        flow["api_base"] = None if api_base == "-" else api_base
        try:
            provider = await ai_provider_repository.create_provider(
                display_name=flow["display_name"],
                provider_kind=flow["provider_kind"],
                protocol=flow["protocol"],
                api_base=flow["api_base"],
                created_by=update.effective_user.id,
            )
        except Exception as exc:
            logger.warning("AI provider create failed type=%s", type(exc).__name__)
            await update.message.reply_text("ثبت Provider انجام نشد. مقدارها را بررسی کنید و دوباره تلاش کنید.")
            context.user_data.pop("ai_admin_flow", None)
            return True
        context.user_data.pop("ai_admin_flow", None)
        await _audit(update.effective_user.id, "ai_provider_created", provider["id"])
        await update.message.reply_text(
            "✅ Provider ساخته شد و به‌صورت پیش‌فرض غیرفعال است. برای فعال‌سازی، ابتدا کلید را از فرم امن ثبت کنید.",
            reply_markup=_home_markup(),
        )
        return True

    if kind == "provider_edit" and step in {"name", "api_base"}:
        provider_id = flow["provider_id"]
        provider = await ai_provider_repository.get_provider(provider_id)
        if provider is None:
            context.user_data.pop("ai_admin_flow", None)
            await update.message.reply_text("Provider پیدا نشد.")
            return True
        display_name = value if step == "name" else provider["display_name"]
        api_base = provider["api_base"] if step == "name" else (None if value == "-" else value)
        if step == "name" and (not value or len(value) > 80):
            await update.message.reply_text("نام باید بین ۱ تا ۸۰ کاراکتر باشد.")
            return True
        if step == "api_base" and api_base is not None:
            try:
                _validate_api_base(api_base)
            except ValueError as exc:
                await update.message.reply_text(f"{exc}\nدوباره وارد کنید یا برای حذف API Base - بفرستید.")
                return True
        await ai_provider_repository.update_provider_details(
            provider_id,
            display_name=display_name,
            api_base=api_base,
            updated_by=update.effective_user.id,
        )
        context.user_data.pop("ai_admin_flow", None)
        await _audit(update.effective_user.id, "ai_provider_updated", provider_id)
        await update.message.reply_text("✅ اطلاعات Provider به‌روزرسانی شد.", reply_markup=_home_markup())
        return True

    if kind == "model_create" and step == "external_id":
        if not value or len(value) > 200:
            await update.message.reply_text("Model ID باید بین ۱ تا ۲۰۰ کاراکتر باشد.")
            return True
        flow["external_model_id"] = value
        flow["step"] = "display_name"
        await update.message.reply_text("نام نمایشی Model را وارد کنید (حداکثر ۱۰۰ کاراکتر):")
        return True

    if kind == "model_create" and step == "display_name":
        if not value or len(value) > 100:
            await update.message.reply_text("نام نمایشی باید بین ۱ تا ۱۰۰ کاراکتر باشد.")
            return True
        try:
            model = await ai_model_repository.create_model(
                flow["provider_id"],
                external_model_id=flow["external_model_id"],
                display_name=value,
            )
        except Exception as exc:
            logger.warning("AI model create failed type=%s", type(exc).__name__)
            await update.message.reply_text("ساخت Model انجام نشد؛ شناسهٔ تکراری یا مقدار نامعتبر است.")
            context.user_data.pop("ai_admin_flow", None)
            return True
        context.user_data.pop("ai_admin_flow", None)
        await _audit(update.effective_user.id, "ai_model_created", model["id"])
        await update.message.reply_text(
            "✅ Model ساخته شد و فعلاً غیرفعال است. قابلیت‌های Vision و Audio را در جزئیات Model تنظیم کنید.",
            reply_markup=_home_markup(),
        )
        return True

    if kind == "model_edit" and step == "display_name":
        model = await ai_model_repository.get_model(flow["model_id"])
        if model is None:
            context.user_data.pop("ai_admin_flow", None)
            await update.message.reply_text("Model پیدا نشد.")
            return True
        if not value or len(value) > 100:
            await update.message.reply_text("نام باید بین ۱ تا ۱۰۰ کاراکتر باشد.")
            return True
        await ai_model_repository.update_model_details(
            model["id"],
            display_name=value,
            supports_chat=model["supports_chat"],
            supports_vision=model["supports_vision"],
            supports_audio_input=model["supports_audio_input"],
            max_output_tokens=model["max_output_tokens"],
        )
        context.user_data.pop("ai_admin_flow", None)
        await _audit(update.effective_user.id, "ai_model_updated", model["id"])
        await update.message.reply_text("✅ نام Model تغییر کرد.", reply_markup=_home_markup())
        return True

    if kind == "model_edit" and step == "tokens":
        if value in {"-", "0"}:
            token_limit = None
        else:
            try:
                token_limit = int(value)
            except ValueError:
                await update.message.reply_text("عدد مثبت یا - برای مقدار پیش‌فرض وارد کنید.")
                return True
            if not 1 <= token_limit <= 2_000_000:
                await update.message.reply_text("عدد باید بین ۱ و ۲٬۰۰۰٬۰۰۰ باشد.")
                return True
        model = await ai_model_repository.get_model(flow["model_id"])
        if model is None:
            context.user_data.pop("ai_admin_flow", None)
            await update.message.reply_text("Model پیدا نشد.")
            return True
        await ai_model_repository.update_model_details(
            model["id"],
            display_name=model["display_name"],
            supports_chat=model["supports_chat"],
            supports_vision=model["supports_vision"],
            supports_audio_input=model["supports_audio_input"],
            max_output_tokens=token_limit,
        )
        context.user_data.pop("ai_admin_flow", None)
        await _audit(update.effective_user.id, "ai_model_updated", model["id"])
        await update.message.reply_text("✅ سقف خروجی Model به‌روزرسانی شد.", reply_markup=_home_markup())
        return True

    context.user_data.pop("ai_admin_flow", None)
    await update.message.reply_text("وضعیت فرم نامعتبر بود؛ از منوی مدیریت AI دوباره شروع کنید.")
    return True


def _validate_api_base(value: str) -> str:
    if not isinstance(value, str) or len(value.strip()) > 2048:
        raise ValueError("API Base معتبر نیست یا بیش از حد طولانی است.")
    parsed = urlsplit(value.strip())
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("API Base باید یک URL عمومی HTTPS و بدون username/password باشد.")
    hostname = parsed.hostname.rstrip(".").lower()
    if hostname in {"localhost", "localhost.localdomain"} or hostname.endswith((".localhost", ".local", ".internal")):
        raise ValueError("آدرس‌های local/internal مجاز نیستند.")
    try:
        ip = ipaddress.ip_address(hostname)
    except ValueError:
        ip = None
    if ip is not None and not ip.is_global:
        raise ValueError("IP خصوصی، loopback یا non-global مجاز نیست.")
    try:
        _ = parsed.port
    except ValueError:
        raise ValueError("پورت API Base نامعتبر است.") from None
    if parsed.query or parsed.fragment:
        raise ValueError("API Base نباید query یا fragment داشته باشد.")
    return value.strip()


async def handle_callback(update: Update, context, data: str) -> None:
    query = update.callback_query
    if not _is_main_admin(update):
        await query.answer(_DENIED, show_alert=True)
        return
    await query.answer()

    if data == "ai_admin:home":
        await query.edit_message_text("🔌 مدیریت Provider و Model", reply_markup=_home_markup())
        return
    if data == "ai_admin:providers":
        await _show_providers(query)
        return
    if data == "ai_admin:provider:add":
        await _start_flow(
            update, context,
            {"kind": "provider_create", "step": "name"},
            "نام نمایشی Provider را وارد کنید (حداکثر ۸۰ کاراکتر):",
        )
        return

    if data.startswith("ai_admin:provider_kind:"):
        flow = context.user_data.get("ai_admin_flow", {})
        provider_kind = data.rsplit(":", 1)[-1]
        if flow.get("kind") != "provider_create" or flow.get("step") != "kind":
            await query.edit_message_text("فرم افزودن Provider منقضی شده است.", reply_markup=_home_markup())
            return
        allowed = {item[1] for item in _PROVIDER_KINDS}
        if provider_kind not in allowed:
            await query.edit_message_text("نوع Provider نامعتبر است.", reply_markup=_home_markup())
            return
        flow["provider_kind"] = provider_kind
        flow["step"] = "protocol"
        rows = [[InlineKeyboardButton(label, callback_data=f"ai_admin:provider_protocol:{protocol}")]
                for label, protocol in _PROTOCOLS]
        await query.edit_message_text("Protocol اتصال را انتخاب کنید:", reply_markup=InlineKeyboardMarkup(rows))
        return

    if data.startswith("ai_admin:provider_protocol:"):
        flow = context.user_data.get("ai_admin_flow", {})
        protocol = data.rsplit(":", 1)[-1]
        if flow.get("kind") != "provider_create" or flow.get("step") != "protocol":
            await query.edit_message_text("فرم افزودن Provider منقضی شده است.", reply_markup=_home_markup())
            return
        if protocol not in {item[1] for item in _PROTOCOLS}:
            await query.edit_message_text("Protocol نامعتبر است.", reply_markup=_home_markup())
            return
        flow["protocol"] = protocol
        flow["step"] = "api_base"
        await query.edit_message_text(
            "API Base را به‌صورت HTTPS وارد کنید.\n"
            "برای Providerهای دارای endpoint پیش‌فرض، - بفرستید.\n"
            "نشانی‌های local/private در این مرحله پذیرفته نمی‌شوند."
        )
        return

    parts = data.split(":")
    if data.startswith("ai_admin:provider:view:"):
        await _show_provider(query, parts[3])
        return
    if data.startswith("ai_admin:provider:toggle:"):
        provider_id = parts[3]
        provider = await ai_provider_repository.get_provider(provider_id)
        if provider is None:
            await _show_providers(query)
            return
        try:
            await ai_provider_repository.set_provider_enabled(
                provider_id, not provider["enabled"], updated_by=update.effective_user.id,
            )
        except ValueError:
            await _show_provider(query, provider_id, "⚠️ برای فعال‌سازی، ابتدا کلید معتبر را ثبت کنید.")
            return
        except SecretStoreError:
            await _show_provider(query, provider_id, "⚠️ اعتبارسنجی Credential موفق نبود؛ Provider فعال نشد.")
            return
        await _audit(update.effective_user.id, "ai_provider_toggled", provider_id)
        await _show_provider(query, provider_id, "✅ وضعیت Provider ذخیره شد.")
        return
    if data.startswith("ai_admin:provider:key:"):
        provider_id = parts[3]
        if not config.AI_SECRET_INTAKE_ENABLED or not config.AI_SECRET_INTAKE_PUBLIC_URL:
            await _show_provider(query, provider_id, "⚠️ فرم HTTPS دریافت کلید هنوز در Environment فعال/پیکربندی نشده است.")
            return
        if not query.message or query.message.chat.type != ChatType.PRIVATE:
            await _show_provider(query, provider_id, "⚠️ برای دریافت لینک امن، پنل را در گفت‌وگوی خصوصی بات باز کنید.")
            return
        try:
            token = await ai_secret_intake.create_secret_intake_session(
                provider_id, created_by=update.effective_user.id,
            )
            link = build_secret_intake_url(config.AI_SECRET_INTAKE_PUBLIC_URL, token)
            # Bearer URL is sent only in the main admin's private chat. Never log it.
            await query.message.reply_text(
                "🔐 لینک یک‌بارمصرف ثبت کلید (اعتبار ۱۰ دقیقه):\n"
                f"{link}\n\n"
                "این لینک محرمانه است و فقط یک بار قابل استفاده خواهد بود.",
                disable_web_page_preview=True,
            )
            await _audit(update.effective_user.id, "ai_secret_intake_link_sent", provider_id)
            await _show_provider(query, provider_id, "✅ لینک ثبت امن کلید در همین گفت‌وگوی خصوصی ارسال شد.")
        except (ValueError, PermissionError, SecretStoreError, ai_secret_intake.SecretIntakeError):
            await _show_provider(query, provider_id, "⚠️ صدور لینک انجام نشد؛ تنظیمات Secret Store و وضعیت Provider را بررسی کنید.")
        except Exception as exc:
            logger.warning("AI secret intake link issue type=%s", type(exc).__name__)
            await _show_provider(query, provider_id, "⚠️ صدور لینک موقتاً انجام نشد.")
        return
    if data.startswith("ai_admin:provider:edit_name:") or data.startswith("ai_admin:provider:edit_base:"):
        provider_id = parts[3]
        provider = await ai_provider_repository.get_provider(provider_id)
        if provider is None:
            await _show_providers(query)
            return
        is_name = ":edit_name:" in data
        await _start_flow(
            update, context,
            {"kind": "provider_edit", "step": "name" if is_name else "api_base", "provider_id": provider_id},
            "نام جدید Provider را وارد کنید:" if is_name
            else "API Base جدید HTTPS را وارد کنید؛ برای حذف API Base، - بفرستید:",
        )
        return

    if data.startswith("ai_admin:models:"):
        await _show_models(query, parts[2])
        return
    if data.startswith("ai_admin:model:add:"):
        provider_id = parts[3]
        provider = await ai_provider_repository.get_provider(provider_id)
        if provider is None:
            await _show_providers(query)
            return
        await _start_flow(
            update, context,
            {"kind": "model_create", "step": "external_id", "provider_id": provider_id},
            "شناسهٔ دقیق Model در Provider را وارد کنید:",
        )
        return
    if data.startswith("ai_admin:model:view:"):
        await _show_model(query, parts[3])
        return
    if data.startswith("ai_admin:model:test:"):
        await _show_connection_test_confirmation(query, parts[3])
        return
    if data.startswith("ai_admin:model:test_confirm:"):
        model_id = parts[3]
        await query.edit_message_text(
            "⏳ آزمون اتصال در حال اجراست؛ درخواست ثابت و کم‌حجم به Provider ارسال می‌شود..."
        )
        try:
            result = await ai_provider_connection_test.run_model_connection_test(
                model_id,
                initiated_by=update.effective_user.id,
            )
        except Exception as exc:
            logger.warning("AI Provider connection test failed type=%s", type(exc).__name__)
            await _show_model(query, model_id, "⚠️ اجرای آزمون کامل نشد؛ وضعیت سرویس و دیتابیس را بررسی کنید.")
            return

        status = result.get("status")
        if status == "success":
            latency = result.get("latency_ms")
            notice = f"✅ اتصال موفق بود. زمان پاسخ: {latency} ms."
            await _audit(update.effective_user.id, "ai_provider_connection_tested", model_id)
        elif status == "cooldown":
            retry_after = int(result.get("retry_after_seconds", 1))
            notice = f"⏳ برای جلوگیری از هزینه و درخواست تکراری، تست این Provider موقتاً محدود است. حدود {retry_after} ثانیه دیگر تلاش کنید."
        elif status == "not_found":
            notice = "⚠️ Model یا Provider دیگر وجود ندارد."
        else:
            error_messages = {
                "auth_error": "احراز هویت Provider رد شد؛ Credential را در فرم امن بررسی کنید.",
                "model_not_found": "شناسهٔ Model در Provider پیدا نشد.",
                "rate_limited": "Provider درخواست را به‌دلیل محدودیت نرخ نپذیرفت.",
                "timeout": "پاسخ Provider در مهلت آزمون دریافت نشد.",
                "network_error": "ارتباط شبکه یا اعتبارسنجی مقصد امن موفق نبود.",
                "secret_unavailable": "Credential در دسترس یا قابل رمزگشایی نیست.",
                "invalid_response": "پاسخ Provider خالی یا نامعتبر بود.",
                "provider_error": "Provider درخواست آزمایشی را نپذیرفت؛ تنظیمات را بررسی کنید.",
            }
            notice = "❌ آزمون اتصال ناموفق بود. " + error_messages.get(
                result.get("error_category"), "خطای کنترل‌شده در آزمون اتصال رخ داد."
            )
            await _audit(update.effective_user.id, "ai_provider_connection_test_failed", model_id)

        await _show_model(query, model_id, notice)
        return
    if data.startswith("ai_admin:model:toggle:"):
        model_id = parts[3]
        model = await ai_model_repository.get_model(model_id)
        if model is None:
            await query.edit_message_text("Model پیدا نشد.", reply_markup=_home_markup())
            return
        try:
            await ai_model_repository.set_model_enabled(model_id, not model["enabled"])
        except ValueError:
            await _show_model(query, model_id, "⚠️ ابتدا Provider را فعال و Credential معتبر را ثبت کنید.")
            return
        except SecretStoreError:
            await _show_model(query, model_id, "⚠️ اعتبار Credential تأیید نشد؛ Model فعال نشد.")
            return
        await _audit(update.effective_user.id, "ai_model_toggled", model_id)
        await _show_model(query, model_id, "✅ وضعیت Model ذخیره شد.")
        return
    if data.startswith("ai_admin:model:cap:"):
        model_id, capability = parts[3], parts[4]
        model = await ai_model_repository.get_model(model_id)
        if model is None:
            await _show_providers(query)
            return
        flag = {"chat": "supports_chat", "vision": "supports_vision", "audio": "supports_audio_input"}.get(capability)
        if flag is None:
            await query.edit_message_text("قابلیت نامعتبر است.", reply_markup=_home_markup())
            return
        values = {
            "supports_chat": model["supports_chat"],
            "supports_vision": model["supports_vision"],
            "supports_audio_input": model["supports_audio_input"],
        }
        values[flag] = not values[flag]
        await ai_model_repository.update_model_details(
            model_id,
            display_name=model["display_name"],
            supports_chat=values["supports_chat"],
            supports_vision=values["supports_vision"],
            supports_audio_input=values["supports_audio_input"],
            max_output_tokens=model["max_output_tokens"],
        )
        await _audit(update.effective_user.id, "ai_model_capabilities_updated", model_id)
        await _show_model(query, model_id, "✅ قابلیت Model به‌روزرسانی شد.")
        return
    if data.startswith("ai_admin:model:rename:"):
        model_id = parts[3]
        await _start_flow(update, context, {"kind": "model_edit", "step": "display_name", "model_id": model_id},
                          "نام نمایشی جدید Model را وارد کنید:")
        return
    if data.startswith("ai_admin:model:tokens:"):
        model_id = parts[3]
        await _start_flow(update, context, {"kind": "model_edit", "step": "tokens", "model_id": model_id},
                          "حداکثر توکن خروجی را به‌صورت عدد مثبت وارد کنید؛ - یعنی مقدار پیش‌فرض Provider:")
        return

    if data == "ai_admin:routes":
        await _show_routes(query)
        return
    if data.startswith("ai_admin:route:view:"):
        await _show_route(query, parts[3])
        return
    if data.startswith("ai_admin:route:toggle:") or data.startswith("ai_admin:route:fallback:"):
        route_key = parts[3]
        route = await ai_route_repository.get_route(route_key)
        if route is None:
            await _show_routes(query)
            return
        enabled = not route["enabled"] if ":toggle:" in data else route["enabled"]
        fallback = not route["include_legacy_fallback"] if ":fallback:" in data else route["include_legacy_fallback"]
        await ai_route_repository.set_route_options(
            route_key,
            enabled=enabled,
            timeout_seconds=route["timeout_seconds"],
            include_legacy_fallback=fallback,
        )
        await _audit(update.effective_user.id, "ai_route_options_updated", route_key)
        await _show_route(query, route_key, "✅ تنظیمات Route ذخیره شد.")
        return
    if data.startswith("ai_admin:route:timeout_menu:"):
        await _show_route_timeout_menu(query, parts[3])
        return
    if data.startswith("ai_admin:route:timeout:"):
        route_key, seconds = parts[3], parts[4]
        route = await ai_route_repository.get_route(route_key)
        try:
            timeout = int(seconds)
        except ValueError:
            await _show_route(query, route_key, "Timeout نامعتبر بود.")
            return
        if route is None or timeout not in _TIMEOUTS:
            await _show_route(query, route_key, "Timeout نامعتبر بود.")
            return
        await ai_route_repository.set_route_options(
            route_key,
            enabled=route["enabled"],
            timeout_seconds=timeout,
            include_legacy_fallback=route["include_legacy_fallback"],
        )
        await _audit(update.effective_user.id, "ai_route_options_updated", route_key)
        await _show_route(query, route_key, "✅ Timeout به‌روزرسانی شد.")
        return
    if data.startswith("ai_admin:route:add:"):
        await _show_route_add_models(query, parts[3])
        return
    if data.startswith("ai_admin:route:addmodel:"):
        await _route_mutate(query, parts[3], action="add", model_id=parts[4])
        await _audit(update.effective_user.id, "ai_route_models_updated", parts[3])
        return
    if data.startswith("ai_admin:route:item:"):
        await _show_route_item(query, parts[3], parts[4])
        return
    if data.startswith("ai_admin:route:itoggle:"):
        await _route_mutate(query, parts[3], action="toggle", model_id=parts[4])
        await _audit(update.effective_user.id, "ai_route_models_updated", parts[3])
        return
    if data.startswith("ai_admin:route:remove:"):
        await _route_mutate(query, parts[3], action="remove", model_id=parts[4])
        await _audit(update.effective_user.id, "ai_route_models_updated", parts[3])
        return
    if data.startswith("ai_admin:route:move:"):
        direction = {"u": "up", "d": "down"}.get(parts[5])
        if direction is None:
            await _show_route(query, parts[3], "جهت جابه‌جایی نامعتبر است.")
            return
        await _route_mutate(query, parts[3], action=direction, model_id=parts[4])
        await _audit(update.effective_user.id, "ai_route_models_updated", parts[3])
        return

    await query.edit_message_text("عملیات مدیریت AI شناخته نشد.", reply_markup=_home_markup())
