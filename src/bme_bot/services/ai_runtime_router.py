"""Per-request immutable snapshots for the dynamic AI Provider Registry.

The snapshot contains public connection metadata only. API credentials are
never cached here; the Secret Store decrypts a credential immediately before
the corresponding LiteLLM call.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit

from .. import config
from ..db import ai_model_repository, ai_provider_repository, ai_route_repository


logger = logging.getLogger(__name__)

ROUTE_KEYS = frozenset({"general", "quiz", "jozve", "vision", "audio"})

# This is a deliberately static allowlist. The admin panel cannot load Python
# modules, provider adapters, or code by name.
_LITELLM_PREFIXES = {
    "openai": "openai",
    "gemini": "gemini",
    "anthropic": "anthropic",
    "openrouter": "openrouter",
    "groq": "groq",
    "mistral": "mistral",
    "deepgram": "deepgram",
}


# LiteLLM 1.94.1 transcription adapters exposed by the app's selected providers.
# OpenAI-compatible custom endpoints are checked by their own configured Base.
_AUDIO_TRANSCRIPTION_LITELLM_PROVIDERS = frozenset({"openai", "deepgram", "mistral"})


def supports_audio_transcription_adapter(protocol: str, provider_kind: str) -> bool:
    if protocol == "openai_compatible":
        return True
    return protocol == "litellm" and provider_kind in _AUDIO_TRANSCRIPTION_LITELLM_PROVIDERS


class APIBaseRejected(ValueError):
    """The configured API Base is not a public HTTPS destination."""


@dataclass(frozen=True, slots=True)
class RuntimeModelRef:
    """Immutable non-secret configuration for one Registry model."""

    provider_id: str
    model_id: str
    provider_kind: str
    protocol: str
    external_model_id: str
    api_base: str | None
    max_output_tokens: int | None
    priority: int
    credential_configured: bool

    @property
    def litellm_model(self) -> str:
        """Map the static provider protocol to an explicit LiteLLM model id."""
        if self.protocol == "openai_compatible":
            if self.provider_kind != "custom" and self.provider_kind not in _LITELLM_PREFIXES:
                raise ValueError("provider kind is not supported by the OpenAI-compatible adapter")
            return f"openai/{self.external_model_id}"

        if self.protocol != "litellm":
            raise ValueError("provider protocol is not supported")

        prefix = _LITELLM_PREFIXES.get(self.provider_kind)
        if prefix is None:
            raise ValueError("provider kind is not supported by the LiteLLM adapter")
        if self.external_model_id.startswith(prefix + "/"):
            return self.external_model_id
        return f"{prefix}/{self.external_model_id}"


@dataclass(frozen=True, slots=True)
class RuntimeRouteSnapshot:
    """Request-local immutable routing configuration; it contains no Secret."""

    route_key: str
    enabled: bool
    timeout_seconds: int
    include_legacy_fallback: bool
    models: tuple[RuntimeModelRef, ...]

    @property
    def has_registry_models(self) -> bool:
        return self.enabled and bool(self.models)


def route_key_for_usage_label(usage_label: str) -> str:
    """Keep usage telemetry labels separate from the model-routing namespace."""
    if usage_label in {"ask", "admin", "general"}:
        return "general"
    if usage_label in {"quiz", "jozve"}:
        return usage_label
    return "general"


def _fallback_snapshot(route_key: str) -> RuntimeRouteSnapshot:
    """Fail open to the existing Environment chain if Registry reads fail."""
    return RuntimeRouteSnapshot(
        route_key=route_key,
        enabled=False,
        timeout_seconds=int(config.AI_CHAIN_TIMEOUT_SECONDS),
        include_legacy_fallback=True,
        models=(),
    )


def _parse_public_https_base(api_base: str) -> tuple[str, int]:
    if not isinstance(api_base, str) or not api_base.strip() or len(api_base) > 2048:
        raise APIBaseRejected("API Base is missing or too long")
    value = api_base.strip()
    parsed = urlsplit(value)
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise APIBaseRejected("API Base must use HTTPS and include a hostname")
    if parsed.username is not None or parsed.password is not None:
        raise APIBaseRejected("API Base must not contain credentials")
    if parsed.query or parsed.fragment:
        raise APIBaseRejected("API Base must not contain a query or fragment")
    try:
        port = parsed.port or 443
    except ValueError:
        raise APIBaseRejected("API Base port is invalid") from None
    if not 1 <= port <= 65535:
        raise APIBaseRejected("API Base port is invalid")

    hostname = parsed.hostname.rstrip(".").lower()
    if not hostname or hostname in {"localhost", "localhost.localdomain"}:
        raise APIBaseRejected("local hostnames are not allowed")
    if hostname.endswith((".localhost", ".local", ".internal", ".lan", ".home")):
        raise APIBaseRejected("local domain suffixes are not allowed")

    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        try:
            hostname = hostname.encode("idna").decode("ascii")
        except UnicodeError:
            raise APIBaseRejected("API Base hostname is invalid") from None
    else:
        address = ipaddress.ip_address(hostname)
        if not address.is_global:
            raise APIBaseRejected("non-public IP literals are not allowed")

    return hostname, port


_DNS_RESOLUTION_TIMEOUT_SECONDS = 3.0


async def _resolve_host_addresses(hostname: str, port: int):
    loop = asyncio.get_running_loop()
    return await asyncio.wait_for(
        loop.getaddrinfo(
            hostname,
            port,
            family=socket.AF_UNSPEC,
            type=socket.SOCK_STREAM,
        ),
        timeout=_DNS_RESOLUTION_TIMEOUT_SECONDS,
    )


async def validate_public_https_base(api_base: str) -> str:
    """Validate hostname and DNS answers before a model is used.

    This rejects non-global addresses returned at snapshot time. It does not
    eliminate DNS rebinding between this check and LiteLLM's connection; a
    production egress proxy/firewall is still required for that boundary.
    """
    hostname, port = _parse_public_https_base(api_base)
    try:
        literal = ipaddress.ip_address(hostname)
    except ValueError:
        literal = None

    if literal is None:
        try:
            records = await _resolve_host_addresses(hostname, port)
        except (OSError, UnicodeError):
            raise APIBaseRejected("API Base hostname could not be resolved") from None

        addresses = set()
        for record in records:
            sockaddr = record[4]
            if not sockaddr:
                continue
            raw_address = str(sockaddr[0]).split("%", 1)[0]
            try:
                address = ipaddress.ip_address(raw_address)
            except ValueError:
                raise APIBaseRejected("DNS returned an invalid address") from None
            addresses.add(address)

        if not addresses:
            raise APIBaseRejected("API Base hostname returned no addresses")
        if any(not address.is_global for address in addresses):
            raise APIBaseRejected("API Base resolves to a non-public address")

    # Return the original configured Base, not a reconstructed URL. Path and
    # trailing slash semantics are owned by the Provider configuration.
    return api_base.strip()


async def load_route_snapshot(
    route_key: str,
    *,
    required_capability: str = "chat",
) -> RuntimeRouteSnapshot:
    """Read Registry state once and build an immutable request-local snapshot.

    Any Registry read failure falls back to the existing Environment chain.
    Invalid individual model metadata is skipped without exposing its value or
    any Secret in logs.
    """
    capability_field = {"chat": "supports_chat", "vision": "supports_vision", "audio": "supports_audio_input"}.get(required_capability)
    if capability_field is None:
        raise ValueError("required_capability must be chat, vision or audio")
    if route_key not in ROUTE_KEYS:
        route_key = "general"

    try:
        route = await ai_route_repository.get_route(route_key)
        if route is None:
            return _fallback_snapshot(route_key)

        enabled = bool(route["enabled"])
        timeout_seconds = int(route["timeout_seconds"])
        include_legacy = bool(route["include_legacy_fallback"])
        if not enabled:
            return RuntimeRouteSnapshot(
                route_key=route_key,
                enabled=False,
                timeout_seconds=timeout_seconds,
                include_legacy_fallback=include_legacy,
                models=(),
            )

        route_items = await ai_route_repository.list_route_models(
            route_key,
            include_disabled=False,
            capability=required_capability,
        )
        models: list[RuntimeModelRef] = []
        checked_bases: dict[str, str] = {}

        for item in route_items:
            try:
                model = await ai_model_repository.get_model(item["model_id"])
                provider = await ai_provider_repository.get_provider(item["provider_id"])
                if model is None or provider is None:
                    continue
                if not model["enabled"] or not model.get(capability_field) or not provider["enabled"]:
                    continue
                if not provider.get("secret_fingerprint"):
                    continue

                protocol = provider["protocol"]
                provider_kind = provider["provider_kind"]
                if required_capability == "audio" and not supports_audio_transcription_adapter(
                    protocol, provider_kind,
                ):
                    raise ValueError("Provider has no LiteLLM audio transcription adapter")
                external_model_id = model["external_model_id"]
                candidate = RuntimeModelRef(
                    provider_id=provider["id"],
                    model_id=model["id"],
                    provider_kind=provider_kind,
                    protocol=protocol,
                    external_model_id=external_model_id,
                    api_base=provider["api_base"],
                    max_output_tokens=model["max_output_tokens"],
                    priority=int(item["priority"]),
                    credential_configured=True,
                )
                # Resolve the adapter/model identifier at snapshot creation so
                # an unsupported type never reaches LiteLLM.
                _ = candidate.litellm_model

                if protocol == "openai_compatible" and not candidate.api_base:
                    raise APIBaseRejected("OpenAI-compatible Provider requires API Base")
                if candidate.api_base:
                    cached = checked_bases.get(candidate.api_base)
                    if cached is None:
                        cached = await validate_public_https_base(candidate.api_base)
                        checked_bases[candidate.api_base] = cached
                    candidate = RuntimeModelRef(
                        provider_id=candidate.provider_id,
                        model_id=candidate.model_id,
                        provider_kind=candidate.provider_kind,
                        protocol=candidate.protocol,
                        external_model_id=candidate.external_model_id,
                        api_base=cached,
                        max_output_tokens=candidate.max_output_tokens,
                        priority=candidate.priority,
                        credential_configured=candidate.credential_configured,
                    )
                models.append(candidate)
            except Exception as exc:
                logger.warning(
                    "AI runtime model skipped provider_id=%s model_id=%s reason=%s",
                    item.get("provider_id", "unknown"),
                    item.get("model_id", "unknown"),
                    type(exc).__name__,
                )

        models.sort(key=lambda model: model.priority)
        return RuntimeRouteSnapshot(
            route_key=route_key,
            enabled=True,
            timeout_seconds=timeout_seconds,
            include_legacy_fallback=include_legacy,
            models=tuple(models),
        )
    except Exception as exc:
        logger.error(
            "AI Registry snapshot unavailable route=%s error_type=%s; using legacy fallback",
            route_key,
            type(exc).__name__,
        )
        return _fallback_snapshot(route_key)



async def route_preflight(
    route_key: str,
    *,
    required_capability: str = "chat",
) -> tuple[bool, bool]:
    """Cheap readiness check for handler UX; deliberately performs no DNS lookup.

    Returns (has_registry_candidate, include_legacy_fallback). Actual API Base
    validation and DNS resolution happen only once when ask() creates its
    request-local RuntimeRouteSnapshot.
    """
    capability_field = {"chat": "supports_chat", "vision": "supports_vision", "audio": "supports_audio_input"}.get(required_capability)
    if capability_field is None:
        raise ValueError("required_capability must be chat, vision or audio")
    if route_key not in ROUTE_KEYS:
        route_key = "general"
    try:
        route = await ai_route_repository.get_route(route_key)
        if route is None:
            return False, True

        include_legacy = bool(route["include_legacy_fallback"])
        if not route["enabled"]:
            return False, include_legacy

        items = await ai_route_repository.list_route_models(
            route_key,
            include_disabled=False,
            capability=required_capability,
        )
        for item in items:
            provider = await ai_provider_repository.get_provider(item["provider_id"])
            if provider is None or not provider["enabled"] or not provider.get("secret_fingerprint"):
                continue
            if required_capability == "audio" and not supports_audio_transcription_adapter(
                provider["protocol"], provider["provider_kind"],
            ):
                continue
            candidate = RuntimeModelRef(
                provider_id=provider["id"],
                model_id=item["model_id"],
                provider_kind=provider["provider_kind"],
                protocol=provider["protocol"],
                external_model_id=item["external_model_id"],
                api_base=provider["api_base"],
                max_output_tokens=None,
                priority=int(item["priority"]),
                credential_configured=True,
            )
            try:
                _ = candidate.litellm_model
            except ValueError:
                continue
            if candidate.protocol == "openai_compatible" and not candidate.api_base:
                continue
            return True, include_legacy
        return False, include_legacy
    except Exception as exc:
        logger.error(
            "AI Registry preflight unavailable route=%s error_type=%s; preserving Legacy fallback",
            route_key,
            type(exc).__name__,
        )
        return False, True
