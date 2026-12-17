import pytest
from fastapi.testclient import TestClient

from bme_web.app import create_app
from bme_web.shop_migrate import migrate
from studentsbme.infrastructure.shop_orders import apply_action, list_orders, order_detail, report
from studentsbme.infrastructure.shop_trials import TrialError, order, quote
from studentsbme.infrastructure.shop_support import (
    claim,
    close_ticket,
    finish,
    open_ticket,
    outbox_for_order,
    tickets_for_order,
)
from studentsbme.shop import initial
from studentsbme.shop.pricing import TrialRate
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import asyncio
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).parent))
from test_web_auth_api import login_web_client, make_auth_settings

RATE = TrialRate(300000, 1000)


def create_store(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    settings = SimpleNamespace(users_db_path=path, equipment_db_path=path.parent / "devices.db")
    asyncio.run(migrate(settings))
    data = initial()
    for item in data.buttons:
        item.enabled = True
        item.capacity = 3
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE users(user_id INTEGER PRIMARY KEY,is_banned INTEGER)")
        db.execute("INSERT INTO users VALUES (42,0),(43,0),(44,0)")
        db.execute("INSERT INTO shop_versions(actor,body) VALUES(42,?)", (data.model_dump_json(),))
    return path


def test_support_ownership_and_queue_recovery(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    p = create_store(tmp_path / "users.db")
    code = quote(p, 42, "shop:2:GP01", RATE, 1001)[0]
    order(p, 42, code, 1002, "accept", RATE)
    with pytest.raises(TrialError):
        open_ticket(p, 43, code, 1003)
    with ThreadPoolExecutor(2) as pool:
        ids = list(pool.map(lambda _: open_ticket(p, 42, code, 1003), range(2)))
    assert ids[0] == ids[1] and len(tickets_for_order(p, code)) == 1
    close_ticket(p, ids[0], 7, 1004)
    close_ticket(p, ids[0], 7, 1005)
    assert tickets_for_order(p, code)[0]["state"] == "closed"
    assert open_ticket(p, 42, code, 1006) != ids[0]

    apply_action(
        p,
        code,
        7,
        "record_test_payment",
        "support-test-event-01",
        method="test_card",
        reference="TEST-12345",
        note="ساختگی",
        now=1010,
    )
    assert outbox_for_order(p, code)[0]["state"] == "pending"
    first = claim(p, 1011, lease_seconds=10)
    assert first and claim(p, 1012) is None
    finish(p, first["outbox_id"], first["lease_token"], "temporary", 1013)
    assert claim(p, 1072) is None
    second = claim(p, 1073, lease_seconds=10)
    assert second and second["outbox_id"] == first["outbox_id"]
    assert claim(p, 1083) is None
    with pytest.raises(TrialError):
        finish(p, second["outbox_id"], second["lease_token"], "done", 1084)
    assert outbox_for_order(p, code)[0]["state"] == "review"


def test_outbox_failure_rolls_back_order_action(tmp_path):
    p = create_store(tmp_path / "users.db")
    code = quote(p, 42, "shop:2:GP01", RATE, 1001)[0]
    order(p, 42, code, 1002, "accept", RATE)
    with sqlite3.connect(p) as db:
        db.execute("""CREATE TRIGGER test_outbox_failure BEFORE INSERT ON shop_trial_outbox
            BEGIN SELECT RAISE(ABORT,'outbox unavailable'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        apply_action(
            p,
            code,
            7,
            "record_test_payment",
            "rollback-test-event-01",
            method="test_card",
            reference="TEST-12345",
            note="ساختگی",
            now=1003,
        )
    assert len(order_detail(p, code)["events"]) == 1
    assert outbox_for_order(p, code) == []


def test_admin_ledger_lifecycle_and_report(tmp_path):
    p = create_store(tmp_path / "users.db")
    code, _, _ = quote(p, 42, "shop:2:GP01", RATE, 1001)
    order(p, 42, code, 1002, "accept", RATE)
    detail = order_detail(p, code)
    assert detail["status"] == "ثبت آزمایشی"
    key = "operation-00001"

    def run(action, **kwargs):
        return apply_action(
            p, code, 7, action, key + str(len(order_detail(p, code)["events"])), now=1003, **kwargs
        )

    with pytest.raises(TrialError):
        run("verify_test_payment", amount=1)
    recorded = run(
        "record_test_payment",
        method="test_card",
        reference="TEST-12345",
        note="رسید ساختگی برای آزمون",
    )
    assert recorded["events"][-1]["actor"] == 7
    with pytest.raises(TrialError):
        run("mark_test_delivered")
    verified = run("verify_test_payment", amount=1260000)
    assert verified["events"][-1]["payload"]["matched_amount_toman"] == 1260000
    delivered = run("mark_test_delivered")
    assert delivered["status"] == "تحویل ساختگی"
    opened = run("open_warranty")
    assert opened["status"] == "درخواست ضمانت"
    resolved = run("resolve_warranty", note="حل آزمایشی")
    assert resolved["status"] == "رسیدگی ضمانت"
    run("request_test_refund")
    refunded = run("approve_test_refund")
    assert refunded["events"][-1]["payload"]["amount_toman"] == 1260000
    assert report(p)["test_paid_toman"] == 1260000
    assert report(p)["test_refunded_toman"] == 1260000
    assert list_orders(p, query=code)["items"][0]["code"] == code
    assert order_detail(p, code)["status"] == "استرداد ساختگی"
    with sqlite3.connect(p) as db:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE shop_trial_events SET action='tampered' WHERE code=?", (code,))
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("DELETE FROM shop_trial_events WHERE code=?", (code,))
    events = order_detail(p, code)["events"]
    assert len({event["idempotency_key"] for event in events}) == len(events)


def test_payment_retry_mismatch_idempotency_and_failed_transaction(tmp_path):
    p = create_store(tmp_path / "users.db")
    code, _, _ = quote(p, 42, "shop:2:GP01", RATE, 1001)
    order(p, 42, code, 1002, "accept", RATE)

    def apply(action, key, **values):
        return apply_action(p, code, 7, action, key, now=1003, **values)

    first = apply(
        "record_test_payment",
        "payment-first-001",
        method="test_card",
        reference="TEST-11111",
        note="رسید ساختگی",
    )
    replay = apply(
        "record_test_payment",
        "payment-first-001",
        method="test_card",
        reference="TEST-11111",
        note="رسید ساختگی",
    )
    assert len(first["events"]) == len(replay["events"]) == 2
    with pytest.raises(TrialError, match="مبلغ با پیش‌فاکتور برابر نیست"):
        apply("verify_test_payment", "verify-mismatch-001", amount=1)
    rejected = apply("reject_test_payment", "reject-payment-001", note="مبلغ مغایر است")
    assert rejected["status"] == "پرداخت ردشده"
    assert list_orders(p, state="open")["total"] == 1

    retried = apply(
        "record_test_payment",
        "payment-retry-001",
        method="test_crypto",
        reference="TEST-22222",
        note="رسید دوم ساختگی",
    )
    assert retried["events"][-1]["payload"]["method"] == "test_crypto"
    paid = apply("verify_test_payment", "verify-retry-001", amount=1260000)
    assert paid["status"] == "پرداخت ساختگی تطبیق‌شده"

    with sqlite3.connect(p) as db:
        db.execute("""CREATE TRIGGER test_interrupt BEFORE INSERT ON shop_trial_events
            WHEN NEW.action='test_delivered' BEGIN SELECT RAISE(ABORT,'simulated interruption'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="simulated interruption"):
        apply("mark_test_delivered", "delivery-interrupt-001")
    assert "mark_test_delivered" in order_detail(p, code)["available_actions"]
    with sqlite3.connect(p) as db:
        db.execute("DROP TRIGGER test_interrupt")
    delivered = apply("mark_test_delivered", "delivery-retry-001")
    assert delivered["status"] == "تحویل ساختگی"
    assert report(p)["test_paid_toman"] == 1260000


def test_admin_web_routes_require_fresh_main_admin(tmp_path):
    settings = replace(make_auth_settings(tmp_path), main_admin_id="42")
    asyncio.run(migrate(settings))
    data = initial()
    for item in data.buttons:
        item.enabled = True
        item.capacity = 1
    with sqlite3.connect(settings.users_db_path) as db:
        db.execute("INSERT INTO shop_versions(actor,body) VALUES(42,?)", (data.model_dump_json(),))
    code, _, _ = quote(settings.users_db_path, 42, "shop:2:GP01", RATE, 1001)
    order(settings.users_db_path, 42, code, 1002, "accept", RATE)
    ticket_id = open_ticket(settings.users_db_path, 42, code, 1003)
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/v1/admin/shop/orders").status_code == 401
        assert client.get("/api/v1/admin/shop/tickets").status_code == 401
        assert client.get(f"/api/v1/admin/shop/orders/{code}/support").status_code == 401
        login_web_client(client, settings)
        assert client.get("/api/v1/admin/shop/orders/report").status_code == 200
        assert client.get("/api/v1/admin/shop/tickets").json()["items"][0]["code"] == code
        result = client.get("/api/v1/admin/shop/orders?q=" + code)
        assert result.status_code == 200 and result.json()["total"] == 1
        assert client.get(f"/api/v1/admin/shop/orders/{code}").json()["buyer_id"] == 42
        payload = {
            "action": "record_test_payment",
            "idempotency_key": "admin-payment-fixture-key",
            "method": "test_card",
            "reference": "TEST-12345",
            "note": "ساختگی",
        }
        assert (
            client.post(f"/api/v1/admin/shop/orders/{code}/actions", json=payload).status_code
            == 403
        )
        client.headers.update({"Origin": "http://testserver"})
        assert (
            client.get(f"/api/v1/admin/shop/orders/{code}/support").json()["tickets"][0][
                "ticket_id"
            ]
            == ticket_id
        )
        with sqlite3.connect(settings.users_db_path) as db:
            db.execute("UPDATE web_sessions SET created_at=unixepoch()-901")
        assert (
            client.post(f"/api/v1/admin/shop/orders/{code}/actions", json=payload).status_code
            == 403
        )
        assert client.post(f"/api/v1/admin/shop/tickets/{ticket_id}/close").status_code == 403
        with sqlite3.connect(settings.users_db_path) as db:
            db.execute("UPDATE web_sessions SET created_at=unixepoch()")
        assert (
            client.post(f"/api/v1/admin/shop/orders/{code}/actions", json=payload).status_code
            == 200
        )
        assert (
            client.post(f"/api/v1/admin/shop/orders/{code}/actions", json=payload).status_code
            == 200
        )
        detail = client.get(f"/api/v1/admin/shop/orders/{code}").json()
        assert len([e for e in detail["events"] if e["action"] == "test_payment_recorded"]) == 1
        support = client.get(f"/api/v1/admin/shop/orders/{code}/support").json()
        assert len(support["outbox"]) == 1
        assert client.post(f"/api/v1/admin/shop/tickets/{ticket_id}/close").status_code == 200
        assert client.get("/api/v1/admin/shop/tickets").json()["items"] == []


def test_upgrade_backfills_existing_trial_orders(tmp_path):
    import aiosqlite
    from studentsbme.infrastructure.shop import MIGRATIONS
    from studentsbme.infrastructure.sqlite_migrations import SQLiteMigrationRunner
    from bme_web.settings import WebSettings

    path = tmp_path / "prior.db"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE users(user_id INTEGER PRIMARY KEY,is_banned INTEGER)")
        db.execute("INSERT INTO users VALUES (42,0)")
    runner = SQLiteMigrationRunner(
        lambda: aiosqlite.connect(path), MIGRATIONS[:2], history_table="shop_schema_migrations"
    )
    assert asyncio.run(runner.apply_pending()) == (1, 2)
    with sqlite3.connect(path) as db:
        db.execute(
            "INSERT INTO shop_trials VALUES(?,?,?,?,?,?,?,?,?)",
            ("TEST-1111222233334444", 42, "GP01", 1, "{}", 100, 200, 101, None),
        )
        db.execute(
            "INSERT INTO shop_trials VALUES(?,?,?,?,?,?,?,?,?)",
            ("TEST-5555666677778888", 42, "GP01", 1, "{}", 100, 200, 101, 110),
        )
    settings = WebSettings.from_env(
        environ={"USERS_DB_PATH": str(path), "EQUIPMENT_DB_PATH": str(tmp_path / "devices.db")}
    )
    assert asyncio.run(migrate(settings))[0] == (3, 4)
    first = order_detail(path, "TEST-1111222233334444")
    closed = order_detail(path, "TEST-5555666677778888")
    assert first["status"] == "ثبت آزمایشی" and "record_test_payment" in first["available_actions"]
    assert closed["status"] == "لغوشده" and closed["available_actions"] == ()


def test_v3_upgrade_and_backup_are_repeatable(tmp_path):
    import aiosqlite
    from studentsbme.infrastructure.shop import MIGRATIONS
    from studentsbme.infrastructure.sqlite_migrations import SQLiteMigrationRunner

    path = tmp_path / "prior.db"
    runner = SQLiteMigrationRunner(
        lambda: aiosqlite.connect(path), MIGRATIONS[:3], history_table="shop_schema_migrations"
    )
    assert asyncio.run(runner.apply_pending()) == (1, 2, 3)
    with sqlite3.connect(path) as db:
        db.execute(
            "INSERT INTO shop_trials VALUES(?,?,?,?,?,?,?,?,?)",
            ("TEST-1111222233334444", 42, "GP01", 1, "{}", 100, 200, 101, None),
        )
        db.execute(
            "INSERT INTO shop_trial_events(code,idempotency_key,actor,action,created,payload) VALUES(?,?,?,?,?,?)",
            ("TEST-1111222233334444", "customer-accept", 42, "order_created", 101, "{}"),
        )
    settings = SimpleNamespace(users_db_path=path, equipment_db_path=tmp_path / "devices.db")
    applied, backup = asyncio.run(migrate(settings))
    assert applied == (4,) and asyncio.run(migrate(settings))[0] == ()
    assert order_detail(path, "TEST-1111222233334444")["status"] == "ثبت آزمایشی"
    with sqlite3.connect(backup) as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert db.execute("SELECT count(*) FROM shop_trial_events").fetchone()[0] == 1
        assert (
            db.execute(
                "SELECT count(*) FROM sqlite_master WHERE name='shop_trial_outbox'"
            ).fetchone()[0]
            == 0
        )
