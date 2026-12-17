"""Registry route commands and credential-bound connection proofs."""

from . import transport, vault, schema


class Conflict(Exception):
    pass


def epoch(db):
    return db.execute(
        "SELECT coalesce(max(revision),0) FROM ai_registry_events WHERE action!='probe'"
    ).fetchone()[0]


def credential(db, pid):
    return db.execute(
        """SELECT id,slot,ciphertext,nonce,key_version,fingerprint
      FROM ai_credentials WHERE provider_id=? ORDER BY slot='candidate' DESC LIMIT 1""",
        (pid,),
    ).fetchone()


def proof(db, cid, mid):
    return db.execute(
        """SELECT result,duration_ms,created BETWEEN unixepoch()-600 AND unixepoch() AND epoch=?
        FROM ai_provider_test_runs WHERE credential=? AND model=? ORDER BY id DESC LIMIT 1""",
        (epoch(db), cid, mid),
    ).fetchone()


def model(db, data):
    row = db.execute(
        """SELECT p.provider_kind,m.external_model_id,m.timeout_seconds,m.max_output_tokens
        FROM ai_models m JOIN ai_providers p ON p.id=m.provider_id JOIN ai_route_models r ON r.model_id=m.id
        WHERE m.id=? AND p.id=? AND r.route_key=? AND m.capability=?""",
        (data.model_id, data.provider, data.route, schema.capability(data.route)),
    ).fetchone()
    if not row:
        raise Conflict
    return row


def begin(db, data, actor):
    info = model(db, data)
    cred = credential(db, data.provider)
    if not cred:
        raise Conflict
    cid, slot, *record = cred
    if db.execute(
        """SELECT 1 FROM ai_provider_test_runs WHERE credential=? AND model=?
         AND created>unixepoch()-15""",
        (cid, data.model_id),
    ).fetchone():
        raise Conflict
    key = vault.unseal(f"{data.provider}:{cid}:{slot}", record)
    run = db.execute(
        """INSERT INTO ai_provider_test_runs(credential,model,epoch,actor,created,result)
        VALUES(?,?,?,?,unixepoch(),'pending')""",
        (cid, data.model_id, epoch(db), actor),
    ).lastrowid
    return run, transport.Target(cid, data.model_id, *info, key)


def quarantine(db, cid):
    if db.execute(
        "UPDATE ai_credentials SET quarantined=1 WHERE id=? AND slot='active' AND quarantined=0",
        (cid,),
    ).rowcount:
        db.execute(
            "INSERT INTO ai_registry_events(actor,action,target) VALUES(0,'quarantine',?)", (cid,)
        )


def activate(db, data):
    pid = data.provider
    cred = credential(db, pid)
    if not cred:
        raise Conflict
    cid, slot, *record = cred
    required = {data.model_id}
    if slot == "candidate":
        required.update(
            mid
            for (mid,) in db.execute(
                "SELECT id FROM ai_models WHERE provider_id=? AND enabled=1", (pid,)
            )
        )
    for mid in required:
        test = proof(db, cid, mid)
        if not test or test[0] != "ok" or not test[2]:
            raise Conflict
    key = vault.unseal(f"{pid}:{cid}:{slot}", record)
    if slot == "candidate":
        sealed = vault.seal(f"{pid}:{cid}:active", key)
        db.execute("DELETE FROM ai_credentials WHERE provider_id=? AND slot='active'", (pid,))
        db.execute(
            """UPDATE ai_credentials SET slot='active',ciphertext=?,nonce=?,key_version=?,fingerprint=?
                      WHERE id=?""",
            (*sealed, cid),
        )
    db.execute("UPDATE ai_credentials SET quarantined=0 WHERE id=?", (cid,))
    db.execute("DELETE FROM ai_cooldowns WHERE credential=? AND model=?", (cid, data.model_id))


def apply(db, data):
    if data.action == "revoke":
        pid = data.provider
        if not db.execute(
            "DELETE FROM ai_credentials WHERE provider_id=? AND slot='active'", (pid,)
        ).rowcount:
            raise Conflict
        db.execute(
            """UPDATE ai_route_models SET enabled=0 WHERE model_id IN
                   (SELECT id FROM ai_models WHERE provider_id=?)""",
            (pid,),
        )
        db.execute("UPDATE ai_models SET enabled=0 WHERE provider_id=?", (pid,))
        db.execute("UPDATE ai_providers SET enabled=0 WHERE id=?", (pid,))
        return pid
    if data.action == "fallback":
        if (
            not data.legacy
            and not db.execute(
                """SELECT 1 FROM ai_route_models r JOIN ai_models m ON r.model_id=m.id
            JOIN ai_credentials c ON c.provider_id=m.provider_id AND c.slot='active'
            WHERE r.route_key=? AND r.enabled=1 AND c.quarantined=0""",
                (data.route,),
            ).fetchone()
        ):
            raise Conflict
        db.execute(
            "UPDATE ai_routes SET include_legacy_fallback=? WHERE route_key=?",
            (data.legacy, data.route),
        )
        return data.route
    model(db, data)
    mid = data.model_id
    if data.action == "priority":
        db.execute(
            "UPDATE ai_route_models SET priority=? WHERE route_key=? AND model_id=?",
            (data.priority, data.route, mid),
        )
    else:
        if data.action == "enable":
            activate(db, data)
        db.execute(
            "UPDATE ai_route_models SET enabled=? WHERE route_key=? AND model_id=?",
            (data.action == "enable", data.route, mid),
        )
        db.execute(
            "UPDATE ai_models SET enabled=EXISTS(SELECT 1 FROM ai_route_models WHERE model_id=? AND enabled=1) WHERE id=?",
            (mid, mid),
        )
        db.execute(
            "UPDATE ai_providers SET enabled=EXISTS(SELECT 1 FROM ai_models WHERE provider_id=? AND enabled=1) WHERE id=?",
            (data.provider, data.provider),
        )
    return f"{data.route}:{mid}"
