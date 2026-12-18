"""Best-effort per-route counters. No prompts, replies, account IDs or credentials."""
import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo


def _today():
    return datetime.now(ZoneInfo("Asia/Tehran")).date()


def _price(target, inputs, outputs):
    # USD per million tokens times token count gives microdollars.
    try:
        rates = json.loads(os.getenv("BME_MODEL_RATES_USD", "{}"), parse_float=Decimal)
        pair = rates[f"{target.kind}/{target.model}"]
        if not isinstance(pair, list) or len(pair) != 2:
            return None
        if any(type(n) not in (int, Decimal) or not 0 <= n <= 1_000_000 for n in pair):
            return None
        return round(pair[0] * inputs + pair[1] * outputs)
    except (KeyError, TypeError, InvalidOperation, ValueError, OverflowError):
        return None


def record(path, target, route, reply, duration_ms):
    usage = reply.usage or {}
    tokens = (usage.get("prompt_tokens"), usage.get("completion_tokens"))
    measured = all(type(n) is int and 0 <= n < 2**31 for n in tokens)
    inputs, outputs = tokens if measured else (0, 0)
    price = _price(target, inputs, outputs) if measured else None
    try:
        uri = Path(path).resolve().as_uri() + "?mode=rw"
        with closing(sqlite3.connect(uri, uri=True, timeout=.05)) as db, db:
            db.execute(
                """INSERT INTO ai_route_daily VALUES(?,?,?,1,?,?,?,?,?,?,?)
                   ON CONFLICT(day,model,route) DO UPDATE SET
                   calls=calls+1, successes=successes+excluded.successes,
                   elapsed_ms=elapsed_ms+excluded.elapsed_ms,
                   input_tokens=input_tokens+excluded.input_tokens,
                   output_tokens=output_tokens+excluded.output_tokens,
                   measured=measured+excluded.measured, priced=priced+excluded.priced,
                   micro_usd=micro_usd+excluded.micro_usd""",
                (_today().isoformat(), target.model_id, route, int(reply.status=="ok"),
                 duration_ms, inputs, outputs, int(measured), int(price is not None), price or 0),
            )
    except (sqlite3.Error, OSError):
        # Never replay a billable operation because stats storage was busy or not migrated.
        return


def summaries(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ai_route_daily'").fetchone():
        return {}
    rows = db.execute(
        """SELECT model,route,sum(calls),sum(successes),sum(elapsed_ms),
                  sum(input_tokens),sum(output_tokens),sum(measured),sum(priced),sum(micro_usd)
           FROM ai_route_daily WHERE day>=? GROUP BY model,route""",
        ((_today()-timedelta(days=6)).isoformat(),),
    )
    return {
        (model,route): dict(calls=n, success_pct=round(100*ok/n,1), mean_ms=round(ms/n),
                            inputs=inputs, outputs=outputs, measured=measured,
                            priced=priced, usd=cost/1_000_000 if priced else None)
        for model,route,n,ok,ms,inputs,outputs,measured,priced,cost in rows if n
    }
