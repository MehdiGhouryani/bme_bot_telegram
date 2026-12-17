"""Pure order-state rules for the private shop simulator."""

from collections.abc import Sequence

LABELS = {
    "order_created": "ثبت آزمایشی",
    "test_payment_recorded": "پرداخت ساختگی ثبت‌شده",
    "test_payment_verified": "پرداخت ساختگی تطبیق‌شده",
    "payment_rejected": "پرداخت ردشده",
    "test_delivered": "تحویل ساختگی",
    "warranty_opened": "درخواست ضمانت",
    "warranty_resolved": "رسیدگی ضمانت",
    "test_refund_requested": "درخواست استرداد ساختگی",
    "test_refund_approved": "استرداد ساختگی",
    "order_cancelled": "لغوشده",
}


def status(events: Sequence[dict]) -> str:
    if not events:
        return "ثبت آزمایشی"
    return LABELS.get(events[-1]["action"], events[-1]["action"])


def next_actions(events: Sequence[dict]) -> tuple[str, ...]:
    actions = {event["action"] for event in events}
    if "order_cancelled" in actions or "test_refund_approved" in actions:
        return ()
    if "order_created" not in actions:
        return ()
    if "test_refund_requested" in actions:
        return ("approve_test_refund",)
    payment_state = next(
        (
            event["action"]
            for event in reversed(events)
            if event["action"]
            in {"test_payment_recorded", "test_payment_verified", "payment_rejected"}
        ),
        None,
    )
    if payment_state == "test_payment_verified":
        if "test_delivered" not in actions:
            return ("mark_test_delivered", "request_test_refund")
        if "warranty_opened" in actions and "warranty_resolved" not in actions:
            return ("resolve_warranty",)
        if "warranty_opened" not in actions:
            return ("open_warranty", "request_test_refund")
        return ("request_test_refund",)
    if payment_state == "payment_rejected":
        return ("record_test_payment", "cancel")
    if payment_state == "test_payment_recorded":
        return ("verify_test_payment", "reject_test_payment", "cancel")
    return ("record_test_payment", "cancel")
