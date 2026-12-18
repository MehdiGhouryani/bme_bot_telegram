"""One consistent route read per request across bot and web processes."""

import asyncio
from time import monotonic
from pathlib import Path
import sqlite3

from studentsbme.application.ai_assistant import (
    AIResponseEmpty,
    AIResponseIncomplete,
    AIServiceUnavailable,
)
from . import store, transport, vault, control, schema, metrics


def snapshot(path, label, *, preflight=False):
    route = label if label in schema.ROUTES else "general"
    if not path or not Path(path).exists():
        return (), True
    with store.transaction(Path(path)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='ai_routes'").fetchone():
            return (), True
        policy = db.execute(
            "SELECT include_legacy_fallback FROM ai_routes WHERE route_key=?", (route,)
        ).fetchone()
        if not policy:
            raise AIServiceUnavailable()
        columns = {row[1] for row in db.execute("PRAGMA table_info(ai_route_models)")}
        if "enabled" not in columns:
            return (), bool(policy[0])
        fields = (
            "1"
            if preflight
            else (
                "p.id,c.id,m.id,p.provider_kind,m.external_model_id,m.timeout_seconds,"
                "m.max_output_tokens,c.ciphertext,c.nonce,c.key_version,c.fingerprint"
            )
        )
        rows = db.execute(
            f"""SELECT {fields} FROM ai_route_models r JOIN ai_models m ON m.id=r.model_id
            JOIN ai_providers p ON p.id=m.provider_id JOIN ai_credentials c ON c.provider_id=p.id
            WHERE r.route_key=? AND m.capability=? AND r.enabled=1 AND m.enabled=1
            AND p.enabled=1 AND c.slot='active' AND c.quarantined=0
            AND NOT EXISTS(SELECT 1 FROM ai_cooldowns WHERE credential=c.id AND model=m.id AND until_ts>unixepoch())
            ORDER BY r.priority""",
            (route, schema.capability(route)),
        )
        if preflight:
            return bool(rows.fetchone()), bool(policy[0])
        targets = []
        keys = {}
        for pid, cid, mid, kind, name, timeout, cap, *record in rows:
            if cid not in keys:
                keys[cid] = vault.unseal(f"{pid}:{cid}:active", record)
            targets.append(transport.Target(cid, mid, kind, name, timeout, cap, keys[cid]))
        return tuple(targets), bool(policy[0])


async def ready(path, label, legacy_ready):
    try:
        available, legacy = await asyncio.to_thread(snapshot, path, label, preflight=True)
        return bool(available or (legacy and legacy_ready))
    except (sqlite3.Error, AIServiceUnavailable, OSError):
        return False


def failure(path, target, status):
    with store.transaction(Path(path), True) as db:
        if status == "auth":
            control.quarantine(db, target.credential)
        else:
            db.execute(
                "INSERT OR REPLACE INTO ai_cooldowns VALUES(?,?,unixepoch()+60)",
                (target.credential, target.model_id),
            )


async def dispatch(path, label, send):
    targets, allow_legacy = await asyncio.to_thread(snapshot, path, label)
    blocked = set()
    for target in targets:
        if target.credential in blocked:
            continue
        started = monotonic()
        reply = await send(target)
        if reply.status != "unsupported":
            await asyncio.to_thread(metrics.record, path, target,
                                    label if label in schema.ROUTES else "general",
                                    reply, round((monotonic()-started)*1000))
        if reply.status in ("auth", "limited", "connect"):
            if reply.status == "auth":
                blocked.add(target.credential)
            await asyncio.to_thread(failure, path, target, reply.status)
            continue
        if reply.status in ("timeout", "upstream"):
            # An upstream may have processed the request. Cool future traffic
            # without replaying the current, potentially billable, operation.
            await asyncio.to_thread(failure, path, target, reply.status)
        if reply.status == "unsupported":
            continue
        return reply, f"{target.kind}/{target.model}"
    if allow_legacy:
        return None
    raise AIServiceUnavailable()


async def ask(path, label, system, question, cap, timeout, chain, record, legacy):
    if label in ("audio", "vision"):
        raise AIServiceUnavailable()
    try:
        async with asyncio.timeout(chain):
            result = await dispatch(
                path,
                label,
                lambda target: transport.complete(target, system, question, cap, timeout),
            )
            if result is None:
                return await legacy()
            reply, name = result
            if record and reply.usage:
                await record(
                    feature=label,
                    model=name,
                    usage=reply.usage,
                    finish_reason="stop" if reply.status == "ok" else reply.status,
                )
            if reply.status == "ok":
                return reply.text, name
            if reply.status == "truncated":
                raise AIResponseIncomplete("length")
            if reply.status in ("invalid", "blocked"):
                raise AIResponseEmpty(blocked=reply.status == "blocked")
            raise AIServiceUnavailable()
    except (sqlite3.Error, vault.SecretStoreError, TimeoutError, OSError):
        raise AIServiceUnavailable() from None
