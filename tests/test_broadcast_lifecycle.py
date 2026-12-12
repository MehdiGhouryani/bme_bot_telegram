"""Regression tests for broadcast task lifecycle integration."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from telegram.ext import ConversationHandler

from bme_bot.handlers import admin, admin_broadcast


@pytest.mark.asyncio
async def test_confirm_broadcast_schedules_worker_through_application(monkeypatch):
    worker_called = asyncio.Event()
    worker_args = {}

    async def fake_worker(context, admin_id, photo_file_id, caption):
        worker_args.update(
            admin_id=admin_id,
            photo_file_id=photo_file_id,
            caption=caption,
        )
        worker_called.set()

    scheduled = []

    def application_create_task(coroutine, *, name=None):
        task = asyncio.create_task(coroutine, name=name)
        scheduled.append(task)
        return task

    monkeypatch.setattr(admin_broadcast, "_broadcast_worker", fake_worker)

    query = SimpleNamespace(
        answer=AsyncMock(),
        edit_message_caption=AsyncMock(),
    )
    update = SimpleNamespace(
        callback_query=query,
        effective_user=SimpleNamespace(id=123),
    )
    context = SimpleNamespace(
        user_data={
            "broadcast_photo_file_id": "photo-id",
            "broadcast_caption": "hello",
        },
        application=SimpleNamespace(create_task=application_create_task),
    )

    result = await admin.confirm_and_send_broadcast(update, context)

    assert result == ConversationHandler.END
    query.answer.assert_awaited_once()
    query.edit_message_caption.assert_awaited_once()
    assert "broadcast_photo_file_id" not in context.user_data
    assert "broadcast_caption" not in context.user_data

    await asyncio.wait_for(worker_called.wait(), timeout=1)
    assert worker_args == {
        "admin_id": 123,
        "photo_file_id": "photo-id",
        "caption": "hello",
    }
    assert len(scheduled) == 1
    assert scheduled[0].get_name() == "broadcast-123"
    await asyncio.gather(*scheduled)
