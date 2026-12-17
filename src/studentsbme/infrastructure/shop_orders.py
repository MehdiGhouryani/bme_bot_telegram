"""Audited order views and actions for the private shop simulator."""

from contextlib import closing
import json
import re
import sqlite3

from studentsbme.shop.orders import next_actions, status
from .shop_trials import TrialError

METHODS = {"test_card": "کارت شبیه‌سازی‌شده", "test_crypto": "رمزارز شبیه‌سازی‌شده"}
NOTES = {"record_test_payment", "reject_test_payment", "resolve_warranty"}


def _events(db, code):
    return [
        dict(row)
        for row in db.execute(
            "SELECT event_id,actor,action,created,payload,idempotency_key FROM shop_trial_events WHERE code=? ORDER BY event_id",
            (code,),
        )
    ]


def _detail(db, row):
    data = json.loads(row["snapshot"])
    events = _events(db, row["code"])
    return dict(
        code=row["code"],
        buyer_id=row["actor"],
        plan=row["plan"],
        revision=row["revision"],
        created=row["created"],
        quote_expires=row["expires"],
        accepted=row["accepted"],
        snapshot=data,
        status=status(events),
        available_actions=next_actions(events),
        events=[dict(event, payload=json.loads(event["payload"])) for event in events],
    )


def list_orders(path, query="", state="all", page=0, page_size=25):
    if (
        len(query) > 80
        or page < 0
        or page > 100000
        or not 1 <= page_size <= 100000
        or state not in {"all", "open", "closed", "paid", "delivered", "refund"}
    ):
        raise ValueError("invalid filter")
    clauses = ["t.accepted IS NOT NULL"]
    args = []
    if query:
        clauses.append(
            "(t.code LIKE ? OR CAST(t.actor AS TEXT)=? OR json_extract(t.snapshot,'$.title') LIKE ?)"
        )
        args.extend([f"%{query}%", query, f"%{query}%"])
    last_action = "(SELECT e.action FROM shop_trial_events e WHERE e.code=t.code ORDER BY e.event_id DESC LIMIT 1)"
    filters = {
        "open": (
            "order_created",
            "test_payment_recorded",
            "test_payment_verified",
            "payment_rejected",
            "warranty_opened",
            "test_refund_requested",
        ),
        "closed": ("order_cancelled", "test_refund_approved"),
        "paid": ("test_payment_verified", "test_delivered"),
        "delivered": ("test_delivered", "warranty_opened", "warranty_resolved"),
        "refund": ("test_refund_requested", "test_refund_approved"),
    }
    if state != "all":
        states = filters[state]
        clauses.append(f"{last_action} IN ({','.join('?' for _ in states)})")
        args.extend(states)
    where = " AND ".join(clauses)
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        total = db.execute(f"SELECT count(*) FROM shop_trials t WHERE {where}", args).fetchone()[0]
        rows = db.execute(
            f"SELECT t.* FROM shop_trials t WHERE {where} ORDER BY t.accepted DESC,t.code DESC LIMIT ? OFFSET ?",
            (*args, page_size + 1, page * page_size),
        ).fetchall()
        items = [_detail(db, row) for row in rows[:page_size]]
        return dict(
            items=items, total=total, page=page, page_size=page_size, has_more=len(rows) > page_size
        )


def order_detail(path, code):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True)) as db, db:
        db.row_factory = sqlite3.Row
        row = db.execute(
            "SELECT * FROM shop_trials WHERE code=? AND accepted IS NOT NULL", (code,)
        ).fetchone()
        if not row:
            raise TrialError("سفارش پیدا نشد")
        return _detail(db, row)


def apply_action(
    path, code, actor, action, key, method=None, reference="", note="", amount=None, now=None
):
    import time

    if not re.fullmatch(r"[A-Za-z0-9_-]{12,64}", key):
        raise ValueError("invalid key")
    if method not in (None, *METHODS) or len(reference) > 80 or len(note) > 300:
        raise ValueError("invalid input")
    if action in NOTES and not note.strip():
        raise ValueError("note required")
    if action == "record_test_payment" and (
        not method or not re.fullmatch(r"TEST-[A-Za-z0-9_-]{4,64}", reference)
    ):
        raise ValueError("test reference required")
    allowed_names = {
        "record_test_payment",
        "verify_test_payment",
        "reject_test_payment",
        "mark_test_delivered",
        "open_warranty",
        "resolve_warranty",
        "request_test_refund",
        "approve_test_refund",
        "cancel",
    }
    if action not in allowed_names:
        raise ValueError("invalid action")
    now = int(time.time()) if now is None else int(now)
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT * FROM shop_trials WHERE code=? AND accepted IS NOT NULL", (code,)
        ).fetchone()
        if not row:
            raise TrialError("سفارش پیدا نشد")
        old = db.execute(
            "SELECT event_id FROM shop_trial_events WHERE code=? AND idempotency_key=?", (code, key)
        ).fetchone()
        if old:
            return order_detail(path, code)
        events = _events(db, code)
        if action not in next_actions(events):
            raise TrialError("این تغییر در وضعیت فعلی مجاز نیست")
        data = json.loads(row["snapshot"])
        payload = {"mode": "simulation"}
        if action == "record_test_payment":
            if reference.startswith("TEST-PAID-"):
                raise ValueError("test only reference required")
            payload.update(
                method=method,
                method_label=METHODS[method],
                reference=reference,
                amount_toman=data["toman"],
                currency="IRR_SIMULATED",
            )
        if action in {"verify_test_payment", "reject_test_payment"}:
            payment = next(
                (
                    json.loads(e["payload"])
                    for e in reversed(events)
                    if e["action"] == "test_payment_recorded"
                ),
                None,
            )
            if not payment:
                raise TrialError("رسید ساختگی ثبت نشده")
            if amount is not None and (
                type(amount) is not int or amount != payment["amount_toman"]
            ):
                raise TrialError("مبلغ با پیش‌فاکتور برابر نیست")
            payload.update(
                payment,
                matched_amount_toman=payment["amount_toman"]
                if action == "verify_test_payment"
                else 0,
            )
        if action == "resolve_warranty":
            payload["outcome"] = note.strip()
        if note:
            payload["note"] = note.strip()
        if action == "approve_test_refund":
            payment = next(
                (
                    json.loads(e["payload"])
                    for e in reversed(events)
                    if e["action"] == "test_payment_verified"
                ),
                None,
            )
            if not payment:
                raise TrialError("پرداخت آزمایشی تطبیق نشده")
            payload.update(amount_toman=payment["amount_toman"], currency="IRR_SIMULATED")
        names = {
            "record_test_payment": "test_payment_recorded",
            "verify_test_payment": "test_payment_verified",
            "reject_test_payment": "payment_rejected",
            "mark_test_delivered": "test_delivered",
            "open_warranty": "warranty_opened",
            "resolve_warranty": "warranty_resolved",
            "request_test_refund": "test_refund_requested",
            "approve_test_refund": "test_refund_approved",
            "cancel": "order_cancelled",
        }
        event = db.execute(
            "INSERT INTO shop_trial_events(code,idempotency_key,actor,action,created,payload) VALUES(?,?,?,?,?,?)",
            (code, key, actor, names[action], now, json.dumps(payload, ensure_ascii=False)),
        )
        db.execute(
            "INSERT INTO shop_trial_outbox(event_id,code,recipient,available) VALUES(?,?,?,?)",
            (event.lastrowid, code, row["actor"], now),
        )
        if action == "cancel":
            db.execute("UPDATE shop_trials SET cancelled=? WHERE code=?", (now, code))
        db.commit()
    return order_detail(path, code)


def report(path):
    totals = {
        "orders": 0,
        "open": 0,
        "delivered": 0,
        "refunds": 0,
        "test_paid_toman": 0,
        "test_refunded_toman": 0,
    }
    page = 0
    while True:
        result = list_orders(path, page=page, page_size=500)
        totals["orders"] = result["total"]
        for item in result["items"]:
            acts = {event["action"] for event in item["events"]}
            totals["open"] += bool(item["available_actions"])
            totals["delivered"] += "test_delivered" in acts
            totals["refunds"] += "test_refund_approved" in acts
            for event in item["events"]:
                payload = event["payload"]
                if event["action"] == "test_payment_verified":
                    totals["test_paid_toman"] += payload.get("matched_amount_toman", 0)
                if event["action"] == "test_refund_approved":
                    totals["test_refunded_toman"] += payload.get("amount_toman", 0)
        if not result["has_more"]:
            break
        page += 1
    return dict(
        **totals,
        currency="تومان شبیه‌سازی‌شده",
        warning="گزارش آزمایشی است و بیانگر گردش مالی واقعی نیست.",
    )
