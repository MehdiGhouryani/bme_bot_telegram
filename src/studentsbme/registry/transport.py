"""Fixed service endpoints. No redirects, environmental proxies or SDK retries."""

import asyncio
from dataclasses import dataclass, field

import httpx

ENDPOINTS = {
    "openai": "https://api.openai.com/v1/chat/completions",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
    "anthropic": "https://api.anthropic.com/v1/messages",
}


@dataclass(frozen=True)
class Target:
    credential: str
    model_id: str
    kind: str
    model: str
    timeout: int
    cap: int
    secret: str = field(repr=False)


@dataclass(frozen=True)
class Reply:
    status: str
    text: str = field(default="", repr=False)
    usage: dict = field(default_factory=dict)


def parse(kind, body):
    usage = body.get("usage") or {}
    if kind == "anthropic":
        stop = body["stop_reason"]
        content = "".join(b["text"] for b in body["content"] if b["type"] == "text")
        inputs, outputs = usage.get("input_tokens"), usage.get("output_tokens")
    else:
        choice = body["choices"][0]
        stop = choice["finish_reason"]
        content = choice["message"].get("content")
        inputs, outputs = usage.get("prompt_tokens"), usage.get("completion_tokens")
    counts = {}
    if all(type(n) is int and 0 <= n < 2**31 for n in (inputs, outputs)):
        counts = dict(
            prompt_tokens=inputs, completion_tokens=outputs, total_tokens=inputs + outputs
        )
    if stop in ("length", "max_tokens"):
        return Reply("truncated", usage=counts)
    if stop in ("content_filter", "refusal"):
        return Reply("blocked", usage=counts)
    if (
        stop not in ("stop", "end_turn", "stop_sequence")
        or not isinstance(content, str)
        or not content.strip()
    ):
        return Reply("invalid", usage=counts)
    return Reply("ok", content.strip(), counts)


async def complete(target, system, question, cap, timeout):
    kind = target.kind
    if kind not in ENDPOINTS:
        return Reply("unsupported")
    messages = [{"role": "user", "content": question}]
    payload = {"model": target.model, "messages": messages}
    limit = min(target.cap, cap)
    if kind == "anthropic":
        headers = {"x-api-key": target.secret, "anthropic-version": "2023-06-01"}
        payload.update(system=system, max_tokens=limit)
    else:
        headers = {"Authorization": "Bearer " + target.secret}
        messages.insert(0, {"role": "system", "content": system})
        payload["max_completion_tokens" if kind == "openai" else "max_tokens"] = limit
    return await request(
        target,
        timeout,
        ENDPOINTS[kind],
        lambda body: parse(kind, body),
        headers=headers,
        json=payload,
    )


async def request(target, timeout, url, decode, **kwargs):
    seconds = min(timeout, target.timeout)
    try:
        async with (
            asyncio.timeout(seconds),
            httpx.AsyncClient(timeout=seconds, follow_redirects=False, trust_env=False) as client,
        ):
            response = await client.post(url, **kwargs)
        if response.status_code in (401, 403):
            return Reply("auth")
        if response.status_code == 429:
            return Reply("limited")
        if 500 <= response.status_code < 600:
            return Reply("upstream")
        if response.status_code != 200:
            return Reply("rejected")
        return decode(response.json())
    except (TimeoutError, httpx.TimeoutException):
        return Reply("timeout")
    except httpx.ConnectError:
        return Reply("connect")
    except (ValueError, TypeError, KeyError, AttributeError, IndexError):
        return Reply("invalid")
    except Exception:
        return Reply("unknown")
