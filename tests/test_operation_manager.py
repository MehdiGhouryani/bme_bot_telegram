import asyncio
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_bot.utils.operation_manager import ManagedOperationManager  # noqa: E402


class FakeApplication:
    def create_task(self, coroutine, *, update=None, name=None):
        return asyncio.create_task(coroutine, name=name)


@pytest.mark.asyncio
async def test_manager_rejects_duplicate_user_operation_and_releases_slot():
    manager = ManagedOperationManager(max_active=2)
    app = FakeApplication()
    started = asyncio.Event()
    blocker = asyncio.Event()

    async def first_operation():
        started.set()
        await blocker.wait()

    async def duplicate_operation():
        raise AssertionError("duplicate operation must not run")

    assert manager.submit(app, user_id=10, feature="ocr", operation=first_operation())
    await started.wait()

    assert not manager.submit(app, user_id=10, feature="stt", operation=duplicate_operation())
    assert manager.active_count == 1

    assert await manager.cancel_user(10)
    assert manager.active_count == 0


@pytest.mark.asyncio
async def test_manager_enforces_global_capacity_without_queuing():
    manager = ManagedOperationManager(max_active=1)
    app = FakeApplication()
    started = asyncio.Event()
    blocker = asyncio.Event()

    async def operation():
        started.set()
        await blocker.wait()

    async def rejected_operation():
        raise AssertionError("operation over capacity must not run")

    assert manager.submit(app, user_id=1, feature="ai", operation=operation())
    await started.wait()
    assert not manager.submit(app, user_id=2, feature="quiz", operation=rejected_operation())
    assert manager.active_count == 1

    await manager.cancel_user(1)
    assert manager.active_count == 0


@pytest.mark.asyncio
async def test_cancel_before_first_task_turn_closes_unstarted_coroutine():
    manager = ManagedOperationManager(cancel_grace_seconds=1)
    app = FakeApplication()

    async def operation():
        raise AssertionError("an immediately cancelled operation must not start")

    operation_coroutine = operation()
    assert manager.submit(
        app, user_id=7, feature="ai", operation=operation_coroutine,
    )

    assert await manager.cancel_user(7)
    assert operation_coroutine.cr_frame is None
    assert manager.active_count == 0


@pytest.mark.asyncio
async def test_cancel_user_does_not_cancel_another_users_task():
    manager = ManagedOperationManager(max_active=3)
    app = FakeApplication()
    started = {1: asyncio.Event(), 2: asyncio.Event()}
    blocker = asyncio.Event()

    async def operation(user_id):
        started[user_id].set()
        await blocker.wait()

    assert manager.submit(app, user_id=1, feature="ocr", operation=operation(1))
    assert manager.submit(app, user_id=2, feature="stt", operation=operation(2))
    await asyncio.gather(started[1].wait(), started[2].wait())

    assert await manager.cancel_user(1)
    assert manager.active_count == 1
    assert 2 in manager._tasks and not manager._tasks[2].cancelled()

    blocker.set()
    await asyncio.gather(*list(manager._tasks.values()))
    await asyncio.sleep(0)
    assert manager.active_count == 0


@pytest.mark.asyncio
async def test_shutdown_stops_admission_and_cancels_active_operations():
    manager = ManagedOperationManager(
        max_active=2, cancel_grace_seconds=1, shutdown_grace_seconds=1,
    )
    app = FakeApplication()
    started = asyncio.Event()
    blocker = asyncio.Event()

    async def operation():
        started.set()
        await blocker.wait()

    async def rejected_operation():
        return None

    assert manager.submit(app, user_id=3, feature="jozve", operation=operation())
    await started.wait()

    await manager.shutdown()

    assert not manager.accepting
    assert manager.active_count == 0
    assert not manager.submit(
        app, user_id=4, feature="ocr", operation=rejected_operation(),
    )


@pytest.mark.asyncio
async def test_cancel_helper_ignores_non_command_updates():
    from types import SimpleNamespace

    from bme_bot.utils.operation_manager import cancel_managed_user_operation

    manager = ManagedOperationManager()
    app = FakeApplication()
    started = asyncio.Event()
    blocker = asyncio.Event()

    async def operation():
        started.set()
        await blocker.wait()

    message = SimpleNamespace(text="سلام", reply_text=None)
    update = SimpleNamespace(
        message=message,
        effective_message=message,
        effective_user=SimpleNamespace(id=99),
        callback_query=None,
    )
    context = SimpleNamespace(
        application=SimpleNamespace(bot_data={"managed_operations": manager}),
    )
    assert manager.submit(app, user_id=99, feature="ai", operation=operation())
    await started.wait()

    assert not await cancel_managed_user_operation(update, context)
    assert manager.active_count == 1
    await manager.cancel_user(99)




@pytest.mark.asyncio
async def test_active_feature_tracks_only_the_running_user_operation():
    manager = ManagedOperationManager(max_active=2)
    app = FakeApplication()
    started = asyncio.Event()
    blocker = asyncio.Event()

    async def operation():
        started.set()
        await blocker.wait()

    assert manager.active_feature(42) is None
    assert manager.submit(app, user_id=42, feature="equipment", operation=operation())
    await started.wait()

    assert manager.active_feature(42) == "equipment"
    assert manager.active_feature(99) is None

    await manager.cancel_user(42)
    assert manager.active_feature(42) is None
