"""Transactional registry for disabled drafts. Runtime activation is separate."""

from contextlib import closing, contextmanager
import sqlite3
from uuid import uuid4

from . import vault
from .schema import ROUTES


class Conflict(Exception):
    pass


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
        dict(id=pid, name=name, kind=kind, candidate=bool(candidate), active=bool(active))
        for pid, name, kind, candidate, active in db.execute("""
        SELECT p.id,p.display_name,p.provider_kind,
            EXISTS(SELECT 1 FROM ai_credentials WHERE provider_id=p.id AND slot='candidate'),
            EXISTS(SELECT 1 FROM ai_credentials WHERE provider_id=p.id AND slot='active')
        FROM ai_providers p ORDER BY p.display_name""")
    ]
    models = [
        dict(
            id=mid,
            provider=pid,
            model=name,
            route=route,
            priority=priority,
            timeout=timeout,
            cap=cap,
        )
        for mid, pid, name, route, priority, timeout, cap in db.execute("""
        SELECT m.id,m.provider_id,m.external_model_id,r.route_key,r.priority,
               m.timeout_seconds,m.max_output_tokens
        FROM ai_models m JOIN ai_route_models r ON r.model_id=m.id
        ORDER BY r.route_key,r.priority""")
    ]
    return dict(revision=_revision(db), providers=providers, models=models)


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
        capability = data.route if data.route in ("vision", "audio") else "chat"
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
        db.execute("INSERT INTO ai_route_models VALUES(?,?,?)", (data.route, mid, data.priority))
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
            "INSERT INTO ai_credentials VALUES(?,?,'candidate',?,?,?,?)", (cid, pid, *encrypted)
        )
        return pid
    raise ValueError


def change(path, actor, data, authorize):
    with transaction(path, True) as db:
        if not authorize(db, actor):
            raise PermissionError
        if data.revision != _revision(db):
            raise Conflict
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
