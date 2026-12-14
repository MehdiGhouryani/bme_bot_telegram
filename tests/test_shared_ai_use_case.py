# tests/test_shared_ai_use_case.py
#
# قرارداد مشترک AI: رزرو قبل از provider، commit/release بر اساس نتیجه،
# معافیت ادمین و رفتار محافظه‌کارانه در cancellation.

import ast
import asyncio
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from studentsbme.application.ai_assistant import (
    AIQuotaExceeded,
    AIResponseEmpty,
    AIResponseIncomplete,
    AIServiceUnavailable,
    AskAIUseCase,
)


class FakeProvider:
    def __init__(self, result=("پاسخ", "test/model"), error=None):
        self.result = result
        self.error = error
        self.calls = []

    async def ask(self, question, prompt, *, usage_label="general"):
        self.calls.append((question, prompt, usage_label))
        if self.error is not None:
            raise self.error
        return self.result


class FakeReservations:
    def __init__(self, result=(True, "OK", "reservation-1")):
        self.result = result
        self.reserve_calls = []
        self.completed = []
        self.released = []

    async def reserve_ai_usage(self, user_id):
        self.reserve_calls.append(user_id)
        return self.result

    async def complete_ai_reservation(self, reservation_id):
        self.completed.append(reservation_id)
        return True

    async def release_ai_reservation(self, reservation_id):
        self.released.append(reservation_id)
        return True


class FakeFeatureUsage:
    def __init__(self):
        self.calls = []

    async def log_usage(self, user_id, feature, detail=None):
        self.calls.append((user_id, feature, detail))


def make_use_case(*, provider=None, reservations=None, feature_usage=None):
    provider = provider or FakeProvider()
    reservations = reservations or FakeReservations()
    feature_usage = feature_usage or FakeFeatureUsage()
    use_case = AskAIUseCase(provider, reservations, feature_usage)
    return use_case, provider, reservations, feature_usage


@pytest.mark.asyncio
async def test_success_commits_quota_and_logs_only_model_metadata():
    use_case, provider, reservations, usage = make_use_case()

    request = await use_case.reserve(42, usage_label="ask")
    async with request:
        answer = await request.ask("سوال", "پرامپت")

    assert answer.text == "پاسخ"
    assert answer.model == "test/model"
    assert provider.calls == [("سوال", "پرامپت", "ask")]
    assert reservations.reserve_calls == [42]
    assert reservations.completed == ["reservation-1"]
    assert reservations.released == []
    assert usage.calls == [(42, "ai", "test/model")]


@pytest.mark.asyncio
async def test_quota_denial_does_not_call_provider_or_create_request():
    provider = FakeProvider()
    reservations = FakeReservations((False, "سهمیه تمام شده", None))
    use_case, _, _, usage = make_use_case(provider=provider, reservations=reservations)

    with pytest.raises(AIQuotaExceeded, match="سهمیه تمام شده"):
        await use_case.reserve(42)

    assert reservations.reserve_calls == [42]
    assert provider.calls == []
    assert usage.calls == []


@pytest.mark.asyncio
async def test_admin_bypasses_reservation_and_can_skip_feature_usage_logging():
    provider = FakeProvider()
    reservations = FakeReservations()
    use_case, _, _, usage = make_use_case(provider=provider, reservations=reservations)

    request = await use_case.reserve(
        7,
        is_admin=True,
        usage_label="admin",
        record_feature_usage=False,
    )
    async with request:
        answer = await request.ask("سوال ادمین", "پرامپت ادمین")

    assert answer.text == "پاسخ"
    assert reservations.reserve_calls == []
    assert reservations.completed == []
    assert reservations.released == []
    assert provider.calls == [("سوال ادمین", "پرامپت ادمین", "admin")]
    assert usage.calls == []


@pytest.mark.asyncio
async def test_empty_provider_response_releases_reservation():
    use_case, _, reservations, usage = make_use_case(
        provider=FakeProvider(error=AIResponseEmpty(blocked=True))
    )
    request = await use_case.reserve(42)

    with pytest.raises(AIResponseEmpty) as exc_info:
        async with request:
            await request.ask("سوال", "پرامپت")

    assert exc_info.value.blocked is True
    assert reservations.released == ["reservation-1"]
    assert reservations.completed == []
    assert usage.calls == []


@pytest.mark.asyncio
async def test_incomplete_provider_response_commits_reservation():
    use_case, _, reservations, usage = make_use_case(
        provider=FakeProvider(error=AIResponseIncomplete("length"))
    )
    request = await use_case.reserve(42)

    with pytest.raises(AIResponseIncomplete):
        async with request:
            await request.ask("سوال", "پرامپت")

    assert reservations.completed == ["reservation-1"]
    assert reservations.released == []
    assert usage.calls == []


@pytest.mark.asyncio
async def test_provider_unavailable_releases_reservation():
    use_case, _, reservations, usage = make_use_case(
        provider=FakeProvider(error=AIServiceUnavailable("unavailable"))
    )
    request = await use_case.reserve(42)

    with pytest.raises(AIServiceUnavailable):
        async with request:
            await request.ask("سوال", "پرامپت")

    assert reservations.released == ["reservation-1"]
    assert reservations.completed == []
    assert usage.calls == []


@pytest.mark.asyncio
async def test_unexpected_provider_error_releases_reservation():
    use_case, _, reservations, usage = make_use_case(
        provider=FakeProvider(error=RuntimeError("provider bug"))
    )
    request = await use_case.reserve(42)

    with pytest.raises(RuntimeError, match="provider bug"):
        async with request:
            await request.ask("سوال", "پرامپت")

    assert reservations.released == ["reservation-1"]
    assert reservations.completed == []
    assert usage.calls == []


@pytest.mark.asyncio
async def test_exiting_without_provider_work_releases_reservation():
    use_case, _, reservations, _ = make_use_case()
    request = await use_case.reserve(42)

    async with request:
        pass

    assert reservations.released == ["reservation-1"]
    assert reservations.completed == []


@pytest.mark.asyncio
async def test_cancellation_before_provider_start_releases_reservation():
    use_case, _, reservations, _ = make_use_case()
    request = await use_case.reserve(42)

    with pytest.raises(asyncio.CancelledError):
        async with request:
            raise asyncio.CancelledError()

    assert reservations.released == ["reservation-1"]
    assert reservations.completed == []


@pytest.mark.asyncio
async def test_cancellation_after_provider_start_commits_reservation():
    use_case, _, reservations, _ = make_use_case(
        provider=FakeProvider(error=asyncio.CancelledError())
    )
    request = await use_case.reserve(42)

    with pytest.raises(asyncio.CancelledError):
        async with request:
            await request.ask("سوال", "پرامپت")

    assert reservations.completed == ["reservation-1"]
    assert reservations.released == []


@pytest.mark.asyncio
async def test_request_cannot_be_executed_twice():
    use_case, _, _, _ = make_use_case()
    request = await use_case.reserve(42)

    async with request:
        await request.ask("سوال", "پرامپت")
        with pytest.raises(RuntimeError, match="only once"):
            await request.ask("سوال دوم", "پرامپت")


def test_shared_ai_use_case_has_no_bot_or_framework_imports():
    source = (
        PROJECT_ROOT / "src" / "studentsbme" / "application" / "ai_assistant.py"
    ).read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported_modules = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_modules.append(node.module)

    forbidden_roots = {"bme_bot", "telegram", "fastapi", "starlette", "litellm"}
    assert not any(
        module.split(".", 1)[0] in forbidden_roots
        for module in imported_modules
    )
