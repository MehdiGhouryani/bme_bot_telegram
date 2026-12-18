"""Registry transactions, safe admin projections and connection checks."""

import asyncio
import sqlite3
from contextlib import closing, contextmanager
from time import monotonic
from uuid import uuid4

from . import control, transport, vault, media, metrics
from .schema import ROUTES, capability as route_capability


Conflict = control.Conflict


@contextmanager
def transaction(path, write=False):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield db


def _revision(db):
    return db.execute("SELECT coalesce(max(revision),0) FROM ai_registry_events").fetchone()[0]


def _event(db, actor, action, target):
    db.execute(
        "INSERT INTO ai_registry_events(actor,action,target) VALUES(?,?,?)", (actor, action, target)
    )


def _snapshot(db):
    providers = [
        dict(
            id=pid,
            name=name,
            kind=kind,
            candidate=bool(candidate),
            active=bool(active),
            quarantined=bool(quarantined),
        )
        for pid, name, kind, candidate, active, quarantined in db.execute("""
        SELECT p.id,p.display_name,p.provider_kind,
            EXISTS(SELECT 1 FROM ai_credentials WHERE provider_id=p.id AND slot='candidate'),
            EXISTS(SELECT 1 FROM ai_credentials WHERE provider_id=p.id AND slot='active'),
            EXISTS(SELECT 1 FROM ai_credentials WHERE provider_id=p.id AND slot='active' AND quarantined=1)
        FROM ai_providers p ORDER BY p.display_name""")
    ]
    totals = metrics.summaries(db)
    models = [
        dict(
            id=mid,
            provider=pid,
            model=name,
            route=route,
            priority=priority,
            timeout=timeout,
            cap=cap,
            enabled=bool(enabled),
            result=result,
            latency=latency,
            verified=bool(valid),
            stats=totals.get((mid, route)),
        )
        for mid, pid, name, route, priority, timeout, cap, enabled, result, latency, valid in db.execute(
            """
        SELECT m.id,m.provider_id,m.external_model_id,r.route_key,r.priority,
               m.timeout_seconds,m.max_output_tokens,r.enabled,t.result,t.duration_ms,
               t.result='ok' AND t.epoch=? AND t.created BETWEEN unixepoch()-600 AND unixepoch()
        FROM ai_models m JOIN ai_route_models r ON r.model_id=m.id
        LEFT JOIN ai_provider_test_runs t ON t.id=(
          SELECT id FROM ai_provider_test_runs WHERE model=m.id AND credential=(
             SELECT id FROM ai_credentials WHERE provider_id=m.provider_id
             ORDER BY slot='candidate' DESC LIMIT 1
          ) ORDER BY id DESC LIMIT 1)
        ORDER BY r.route_key,r.priority""",
            (control.epoch(db),),
        )
    ]
    return dict(
        legacy=dict(db.execute("SELECT route_key, include_legacy_fallback FROM ai_routes")),
        revision=_revision(db),
        providers=providers,
        models=models,
    )


def read(path):
    with transaction(path) as db:
        return _snapshot(db)


def _draft(db, data):
    if data.action == "provider":
        pid = uuid4().hex
        db.execute(
            "INSERT INTO ai_providers(id,display_name,provider_kind,protocol) VALUES(?,?,?,'litellm')",
            (pid, data.name, data.kind),
        )
        return pid
    pid = data.provider
    if not db.execute("SELECT 1 FROM ai_providers WHERE id=?", (pid,)).fetchone():
        raise Conflict
    if data.action == "remove_provider":
        if not db.execute("DELETE FROM ai_providers WHERE id=? AND enabled=0", (pid,)).rowcount:
            raise Conflict
        return pid
    if data.action == "remove_model":
        if not db.execute(
            """DELETE FROM ai_route_models WHERE route_key=? AND model_id=?
          AND EXISTS(SELECT 1 FROM ai_models WHERE id=? AND provider_id=? AND enabled=0)""",
            (data.route, data.model_id, data.model_id, pid),
        ).rowcount:
            raise Conflict
        db.execute(
            """DELETE FROM ai_models WHERE id=? AND NOT EXISTS
                   (SELECT 1 FROM ai_route_models WHERE model_id=?)""",
            (data.model_id, data.model_id),
        )
        return data.model_id
    if data.action == "model":
        if data.route not in ROUTES:
            raise ValueError
        capability = route_capability(data.route)
        mid = uuid4().hex
        db.execute(
            """INSERT INTO ai_models(id,provider_id,external_model_id,capability,timeout_seconds,max_output_tokens)
                      VALUES(?,?,?,?,?,?) ON CONFLICT(provider_id,external_model_id,capability) DO NOTHING""",
            (mid, pid, data.model, capability, data.timeout, data.cap),
        )
        mid, timeout, cap = db.execute(
            """SELECT id,timeout_seconds,max_output_tokens FROM ai_models
                    WHERE provider_id=? AND external_model_id=? AND capability=?""",
            (pid, data.model, capability),
        ).fetchone()
        if (timeout, cap) != (data.timeout, data.cap):
            raise Conflict
        db.execute(
            "INSERT INTO ai_route_models(route_key,model_id,priority) VALUES(?,?,?)",
            (data.route, mid, data.priority),
        )
        return mid
    if data.action == "discard":
        if not db.execute(
            "DELETE FROM ai_credentials WHERE provider_id=? AND slot='candidate'", (pid,)
        ).rowcount:
            raise Conflict
        return pid
    if data.action == "stage":
        cid = uuid4().hex
        encrypted = vault.seal(f"{pid}:{cid}:candidate", data.secret.get_secret_value())
        db.execute(
            "INSERT INTO ai_credentials VALUES(?,?,'candidate',?,?,?,?,0)", (cid, pid, *encrypted)
        )
        return pid
    raise ValueError


def change(path, actor, data, authorize):
    with transaction(path, True) as db:
        if not authorize(db, actor):
            raise PermissionError
        if data.revision != _revision(db):
            raise Conflict
        if data.action == "probe":
            job = control.begin(db, data, actor)
            _event(db, actor, "probe", data.model_id)
            return job
        if data.action in ("priority", "enable", "disable", "fallback", "revoke"):
            target = control.apply(db, data)
        else:
            target = _draft(db, data)
        _event(db, actor, data.action, target)
        return _snapshot(db)


def rotate(path, *, apply=False):
    """Authenticate all rows before committing a master-key rotation."""
    with transaction(path, apply) as db:
        current, _ = vault._active_master_key()
        count = 0
        rows = db.execute("""SELECT provider_id,id,slot,ciphertext,nonce,key_version,fingerprint
                           FROM ai_credentials""").fetchall()
        for pid, cid, slot, *record in rows:
            identity = f"{pid}:{cid}:{slot}"
            plaintext = vault.unseal(identity, record)
            if record[2] == current:
                continue
            count += 1
            if apply:
                encrypted = vault.seal(identity, plaintext)
                db.execute(
                    """UPDATE ai_credentials SET ciphertext=?,nonce=?,key_version=?,fingerprint=?
                           WHERE id=?""",
                    (*encrypted, cid),
                )
        if apply and count:
            _event(db, 0, "rotate_master", current)
        return count


async def probe(path, actor, data, authorize):
    run, target = await asyncio.to_thread(change, path, actor, data, authorize)
    start = monotonic()
    result = "interrupted"

    def finish():
        with transaction(path, True) as db:
            db.execute(
                "UPDATE ai_provider_test_runs SET result=?,duration_ms=? WHERE id=?",
                (result, round((monotonic() - start) * 1000), run),
            )
            if result == "auth":
                control.quarantine(db, target.credential)
            if authorize(db, actor):
                return _snapshot(db)

    try:
        if data.route in ("vision", "audio"):
            result = await media.probe(target, data.route)
        else:
            reply = await transport.complete(
                target,
                "Only return the requested letters.",
                "Return O followed by K without spaces.",
                16,
                10,
            )
            result = "invalid" if reply.status == "ok" and reply.text != "OK" else reply.status
    finally:
        snapshot = await asyncio.shield(asyncio.to_thread(finish))
    if snapshot is None:
        raise PermissionError
    return snapshot
