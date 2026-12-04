"""Bounded lifecycle management for long-running user operations."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine
from typing import Any

logger = logging.getLogger(__name__)

OPERATION_MANAGER_KEY = "managed_operations"
DEFAULT_BUSY_MESSAGE = (
    "یک عملیات دیگر برای شما در حال اجراست. ابتدا آن را تمام کنید "
    "یا با دستور /cancel لغوش کنید."
)


class ManagedOperationManager:
    """Track at most one expensive operation per user and a bounded global total.

    There is deliberately no waiting queue: when capacity is exhausted the
    caller gets an immediate busy response instead of accumulating work that
    may run long after the original request is no longer relevant.
    """

    def __init__(
        self,
        *,
        max_active: int = 6,
        cancel_grace_seconds: float = 5.0,
        shutdown_grace_seconds: float = 10.0,
    ) -> None:
        if max_active < 1:
            raise ValueError("max_active must be at least one")
        if cancel_grace_seconds < 0 or shutdown_grace_seconds < 0:
            raise ValueError("grace periods cannot be negative")
        self._max_active = max_active
        self._cancel_grace_seconds = cancel_grace_seconds
        self._shutdown_grace_seconds = shutdown_grace_seconds
        self._tasks: dict[int, asyncio.Task[Any]] = {}
        self._features: dict[int, str] = {}
        self._accepting = True

    @property
    def active_count(self) -> int:
        return sum(not task.done() for task in self._tasks.values())

    @property
    def accepting(self) -> bool:
        return self._accepting

    def active_feature(self, user_id: int) -> str | None:
        """Return the feature currently owned by this user, if it is still running."""
        task = self._tasks.get(user_id)
        if task is None:
            return None
        if task.done():
            self._discard_finished(user_id, task)
            return None
        return self._features.get(user_id)

    @staticmethod
    def _close_unstarted(operation: Coroutine[Any, Any, Any]) -> None:
        close = getattr(operation, "close", None)
        if callable(close):
            close()

    def _discard_finished(self, user_id: int, task: asyncio.Task[Any]) -> None:
        if self._tasks.get(user_id) is task:
            self._tasks.pop(user_id, None)
            self._features.pop(user_id, None)

    async def _run(
        self,
        user_id: int,
        feature: str,
        operation: Coroutine[Any, Any, Any],
    ) -> Any:
        try:
            return await operation
        except asyncio.CancelledError:
            logger.info("managed operation cancelled user_id=%s feature=%s", user_id, feature)
            raise

    def submit(
        self,
        application: Any,
        *,
        user_id: int,
        feature: str,
        operation: Coroutine[Any, Any, Any],
        update: Any = None,
    ) -> bool:
        """Schedule an operation, returning False when admission is refused."""
        if not self._accepting:
            self._close_unstarted(operation)
            return False

        # A done callback normally removes finished tasks; prune defensively
        # before admission so a just-completed task never blocks a new request.
        for existing_user_id, task in list(self._tasks.items()):
            if task.done():
                self._discard_finished(existing_user_id, task)

        existing = self._tasks.get(user_id)
        if existing is not None or len(self._tasks) >= self._max_active:
            self._close_unstarted(operation)
            return False

        started = False

        async def run_operation() -> Any:
            nonlocal started
            started = True
            return await self._run(user_id, feature, operation)

        try:
            task = application.create_task(
                run_operation(),
                update=update,
                name=f"operation:{feature}:{user_id}",
            )
        except Exception:
            self._close_unstarted(operation)
            raise

        self._tasks[user_id] = task
        self._features[user_id] = feature

        def on_done(completed: asyncio.Task[Any]) -> None:
            # A task cancelled before its first event-loop turn never enters
            # run_operation(), so explicitly close its captured coroutine.
            if not started:
                self._close_unstarted(operation)
            self._discard_finished(user_id, completed)

        task.add_done_callback(on_done)
        return True

    async def cancel_user(self, user_id: int) -> bool:
        """Request cancellation of the operation owned by this user."""
        task = self._tasks.get(user_id)
        if task is None or task.done():
            if task is not None:
                self._discard_finished(user_id, task)
            return False

        task.cancel()
        await asyncio.wait({task}, timeout=self._cancel_grace_seconds)
        await asyncio.sleep(0)
        return True

    async def shutdown(self) -> None:
        """Stop admission and cancel outstanding operations before PTB drains tasks."""
        self._accepting = False
        tasks = [task for task in self._tasks.values() if not task.done()]
        for task in tasks:
            task.cancel()

        if tasks:
            _done, pending = await asyncio.wait(
                tasks, timeout=self._shutdown_grace_seconds,
            )
            if pending:
                logger.error(
                    "managed operations exceeded shutdown grace period pending=%s",
                    len(pending),
                )
            await asyncio.sleep(0)


def get_operation_manager(application_or_context: Any) -> ManagedOperationManager | None:
    """Return the manager from an Application or CallbackContext, if installed."""
    application = getattr(application_or_context, "application", application_or_context)
    bot_data = getattr(application, "bot_data", None)
    getter = getattr(bot_data, "get", None)
    if not callable(getter):
        return None
    manager = getter(OPERATION_MANAGER_KEY)
    return manager if isinstance(manager, ManagedOperationManager) else None


async def cancel_managed_user_operation(update: Any, context: Any) -> bool:
    """Cancel the current user's task only when this update is /cancel."""
    if getattr(update, "callback_query", None) is not None:
        return False

    message = getattr(update, "effective_message", None)
    command_text = getattr(message, "text", None)
    if not isinstance(command_text, str) or not command_text.strip():
        return False
    command = command_text.strip().split(maxsplit=1)[0].split("@", 1)[0]
    if command.casefold() != "/cancel":
        return False

    user = getattr(update, "effective_user", None)
    manager = get_operation_manager(context)
    if manager is None or user is None:
        return False
    return await manager.cancel_user(user.id)


async def dispatch_user_operation(
    context: Any,
    update: Any,
    feature: str,
    operation: Coroutine[Any, Any, Any],
    *,
    busy_message: str = DEFAULT_BUSY_MESSAGE,
) -> Any:
    """Run inline in isolated handler tests, otherwise schedule a bounded task."""
    manager = get_operation_manager(context)
    if manager is None:
        return await operation

    user = getattr(update, "effective_user", None)
    if user is None:
        ManagedOperationManager._close_unstarted(operation)
        return False

    accepted = manager.submit(
        context.application,
        user_id=user.id,
        feature=feature,
        operation=operation,
        update=update,
    )
    if accepted:
        return True

    message = getattr(update, "effective_message", None)
    if manager.accepting and message is not None:
        await message.reply_text(busy_message)
    return False
