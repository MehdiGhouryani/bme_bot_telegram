"""Verify Telegram Mini App launch data before using its identity."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import hmac
import json
import re
from urllib.parse import parse_qsl

MAX_AGE = 300


@dataclass(frozen=True, slots=True)
class MiniAppIdentity:
    user_id: int
    first_name: str
    last_name: str | None
    username: str | None
    proof_hash: str
    proof_expires_at: int


def validate_init_data(raw: object, bot_token: str, now: int) -> MiniAppIdentity:
    if not isinstance(raw, str) or not raw or len(raw) > 8192:
        raise ValueError("invalid Telegram launch")
    try:
        pairs = parse_qsl(raw, strict_parsing=True, keep_blank_values=True, max_num_fields=32)
        fields = dict(pairs)
        if len(fields) != len(pairs) or any(not re.fullmatch(r"[a-zA-Z0-9_]+", key) for key in fields):
            raise ValueError("invalid launch fields")
        received = fields.pop("hash")
        if not re.fullmatch(r"[a-f0-9]{64}", received):
            raise ValueError("invalid hash")
        check = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
        secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
        expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(received, expected):
            raise ValueError("invalid signature")
        auth_date = int(fields["auth_date"])
        if auth_date > now + 30 or auth_date + MAX_AGE <= now:
            raise ValueError("expired launch")
        user = json.loads(fields["user"])
        if not isinstance(user, dict) or type(user.get("id")) is not int or not 0 < user["id"] < 2**52:
            raise ValueError("invalid Telegram user")
        def name(key: str) -> str | None:
            value = user.get(key)
            if value is None:
                return None
            if not isinstance(value, str) or len(value) > 256:
                raise ValueError("invalid profile")
            return value.strip() or None
        first_name = name("first_name")
        if not first_name:
            raise ValueError("missing first name")
        return MiniAppIdentity(
            user["id"], first_name, name("last_name"), name("username"),
            received, auth_date + MAX_AGE,
        )
    except (KeyError, TypeError, ValueError, UnicodeError) as exc:
        raise ValueError("invalid Telegram launch") from exc
