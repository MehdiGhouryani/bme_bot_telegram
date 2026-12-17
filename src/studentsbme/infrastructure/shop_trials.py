"""Private simulator. A quote becomes an order only on explicit acceptance."""

from contextlib import closing, contextmanager
import json
import secrets
import sqlite3

from studentsbme.shop import Catalog


class TrialError(Exception):
    pass


@contextmanager
def connection(path, actor, write=False):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        if not db.execute(
            "SELECT 1 FROM users WHERE user_id=? AND is_banned=0", (actor,)
        ).fetchone():
            raise TrialError("دسترسی ندارید.")
        yield db


def latest(db):
    version, raw = db.execute(
        "SELECT revision,body FROM shop_versions ORDER BY revision DESC LIMIT 1"
    ).fetchone()
    return version, Catalog.model_validate_json(raw)


def active(catalog, version, key):
    try:
        plan = catalog.resolve(key, version)
    except ValueError:
        raise TrialError("منو تغییر کرده است. دوباره انتخاب کنید.") from None
    if plan.kind != "plan":
        raise TrialError("طرح نامعتبر")
    return plan


def quote(path, actor, key, rate, now):
    if not rate or not rate.valid(now):
        raise TrialError("نرخ آزمایشی معتبر نیست.")
    with connection(path, actor, True) as db:
        version, catalog = latest(db)
        plan = active(catalog, version, key)
        total = rate.amount(plan.price)
        if not plan.capacity or total < 1:
            raise TrialError("طرح قابل سفارش نیست.")
        snapshot = dict(
            title=plan.title,
            price=plan.price,
            toman=total,
            rial=total * 10,
            source="sandbox",
            rate=rate.toman,
            observed=rate.observed,
            terms=catalog.preview(rate.fields)[plan.id]["full_rich"],
            plan=plan.model_dump(),
        )
        code = "TEST-" + secrets.token_hex(8)
        expires = min(now + 600, rate.observed + 600)
        db.execute(
            "INSERT INTO shop_trials(code,actor,plan,revision,snapshot,created,expires) VALUES(?,?,?,?,?,?,?)",
            (code, actor, plan.id, version, json.dumps(snapshot, ensure_ascii=False), now, expires),
        )
        return code, snapshot, expires


def order(path, actor, code, now, action="read", rate=None):
    with connection(path, actor, action != "read") as db:
        row = db.execute(
            "SELECT * FROM shop_trials WHERE actor=? AND code=?", (actor, code)
        ).fetchone()
        if not row:
            raise TrialError("سفارش پیدا نشد.")
        data = json.loads(row["snapshot"])
        accepted, cancelled = row["accepted"], row["cancelled"]
        if action == "accept" and not accepted:
            version, catalog = latest(db)
            if (
                cancelled
                or now >= row["expires"]
                or row["revision"] != version
                or not rate
                or not rate.valid(now)
                or (data["rate"], data["observed"]) != (rate.toman, rate.observed)
            ):
                raise TrialError("نرخ، زمان یا شرایط تغییر کرده است. پیش‌فاکتور تازه بگیرید.")
            plan = active(catalog, version, f"shop:{version}:{row['plan']}")
            used = db.execute(
                "SELECT count(*) FROM shop_trials WHERE plan=? AND accepted IS NOT NULL AND cancelled IS NULL",
                (plan.id,),
            ).fetchone()[0]
            if used >= plan.capacity:
                raise TrialError("ظرفیت تکمیل است.")
            db.execute("UPDATE shop_trials SET accepted=? WHERE code=?", (now, code))
            db.execute(
                "INSERT INTO shop_trial_events(code,idempotency_key,actor,action,created,payload) VALUES(?,?,?,?,?,?)",
                (
                    code,
                    "customer-accept",
                    actor,
                    "order_created",
                    now,
                    json.dumps({"mode": "simulation"}),
                ),
            )
            accepted = now
        if action == "cancel" and not cancelled and accepted:
            from studentsbme.shop.orders import next_actions

            actions = [
                dict(x)
                for x in db.execute(
                    "SELECT action FROM shop_trial_events WHERE code=? ORDER BY event_id", (code,)
                )
            ]
            if "cancel" not in next_actions(actions):
                raise TrialError("لغو در این وضعیت باید توسط مدیر بررسی شود.")
        if action == "cancel" and not cancelled and (accepted or now < row["expires"]):
            db.execute("UPDATE shop_trials SET cancelled=? WHERE code=?", (now, code))
            if accepted:
                db.execute(
                    "INSERT OR IGNORE INTO shop_trial_events(code,idempotency_key,actor,action,created,payload) VALUES(?,?,?,?,?,?)",
                    (
                        code,
                        "customer-cancel",
                        actor,
                        "order_cancelled",
                        now,
                        json.dumps(
                            {"mode": "simulation", "note": "لغو توسط خریدار"}, ensure_ascii=False
                        ),
                    ),
                )
            cancelled = now
        if not accepted and not cancelled:
            raise TrialError("این پیش‌فاکتور هنوز سفارش نشده است.")
        events = (
            [
                dict(x)
                for x in db.execute(
                    "SELECT action FROM shop_trial_events WHERE code=? ORDER BY event_id", (code,)
                )
            ]
            if accepted
            else []
        )
        from studentsbme.shop.orders import status as order_status

        current = (
            order_status(events) if accepted else ("منقضی" if now >= row["expires"] else "لغوشده")
        )
        return dict(data, status=current, expires=row["expires"], accepted=accepted)


def history(db, actor, page):
    return db.execute(
        """SELECT code,accepted FROM shop_trials WHERE actor=? AND accepted IS NOT NULL
                       ORDER BY accepted DESC,code LIMIT 7 OFFSET ?""",
        (actor, page * 6),
    ).fetchall()
