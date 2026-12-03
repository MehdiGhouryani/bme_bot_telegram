"""Best-effort cleanup for cancelled long-running user operations.

Quota reservations are durable so crashes cannot silently restore capacity.
When cancellation interrupts a provider call, its outcome may be unknown; in
that case the reservation is committed conservatively. Cancellation before a
provider call releases the reservation.
"""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

logger = logging.getLogger(__name__)

ReservationAction = Callable[[str], Awaitable[bool]]


async def cleanup_cancelled_operation(
    *,
    feature: str,
    processing_message: Any | None,
    reservation_id: str | None,
    provider_started: bool,
    release_reservation: ReservationAction | None = None,
    complete_reservation: ReservationAction | None = None,
) -> None:
    """Settle an interrupted operation without swallowing its cancellation.

    If a provider call has started, the remote outcome may be ambiguous and
    quota is committed. Before provider work begins, capacity is safely
    released. The temporary Telegram message is deleted best-effort.
    """
    if reservation_id:
        action = complete_reservation if provider_started else release_reservation
        if action is not None:
            try:
                await action(reservation_id)
            except Exception as exc:
                logger.warning(
                    "cancelled operation quota cleanup failed feature=%s "
                    "provider_started=%s error_type=%s",
                    feature,
                    provider_started,
                    type(exc).__name__,
                )

    if processing_message is not None:
        try:
            await processing_message.delete()
        except Exception as exc:
            logger.debug(
                "cancelled operation message cleanup failed feature=%s error_type=%s",
                feature,
                type(exc).__name__,
            )

    logger.info(
        "operation cancelled feature=%s provider_started=%s",
        feature,
        provider_started,
    )
