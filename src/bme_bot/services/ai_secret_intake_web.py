"""Loopback-only HTTPS-proxied web intake for AI provider credentials.

TLS is terminated by the configured reverse proxy. This service binds only to
127.0.0.1, disables aiohttp access logging, and never accepts credentials in a
URL, query string, cookie, or Telegram update.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import re
from urllib.parse import urlsplit

from aiohttp import web

from .. import config
from . import ai_secret_intake
from .ai_secret_store import SecretStoreError


logger = logging.getLogger(__name__)

_SETUP_SCRIPT = r"""
"use strict";
(() => {
  let token = window.location.hash.slice(1);
  window.history.replaceState(null, document.title, window.location.pathname);
  const form = document.getElementById("credential-form");
  const input = document.getElementById("credential");
  const button = document.getElementById("submit-button");
  const status = document.getElementById("status");
  const show = (message, isError) => {
    status.textContent = message;
    status.dataset.error = isError ? "true" : "false";
  };

  if (!/^[A-Za-z0-9_-]{43}$/.test(token)) {
    show("این لینک معتبر نیست یا اعتبار آن به پایان رسیده است. از پنل ادمین لینک تازه بگیرید.", true);
    button.disabled = true;
    return;
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const credential = input.value;
    if (!credential) {
      show("کلید API را وارد کنید.", true);
      return;
    }
    button.disabled = true;
    show("در حال ذخیره‌سازی امن کلید…", false);
    try {
      const response = await fetch("/ai-secret/submit", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "Authorization": "Bearer " + token
        },
        body: JSON.stringify({credential}),
        cache: "no-store",
        credentials: "omit",
        redirect: "error"
      });
      input.value = "";
      if (response.ok) {
        token = "";
        show("کلید با موفقیت ذخیره شد. این لینک دیگر قابل استفاده نیست.", false);
        button.disabled = true;
      } else if (response.status === 400) {
        show("کلید واردشده معتبر نیست یا خالی است. مقدار را بررسی و دوباره تلاش کنید.", true);
        button.disabled = false;
      } else if (response.status === 401) {
        token = "";
        show("این لینک منقضی یا قبلاً استفاده شده است. از پنل ادمین لینک تازه بگیرید.", true);
        button.disabled = true;
      } else {
        show("ذخیره‌سازی موقتاً انجام نشد. از ادمین بخواهید وضعیت را بررسی کند؛ در صورت نیاز لینک تازه بسازد.", true);
        button.disabled = false;
      }
    } catch (_error) {
      show("ارتباط برقرار نشد. صفحه را باز نگه دارید و دوباره تلاش کنید؛ در صورت نامشخص‌بودن نتیجه، لینک تازه بگیرید.", true);
      button.disabled = false;
    }
  });
})();
"""

_SETUP_HTML = r"""<!doctype html>
<html lang="fa" dir="rtl">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="robots" content="noindex,nofollow,noarchive">
  <title>ثبت امن کلید اتصال</title>
  <style>
    :root { color-scheme: light; font-family: Tahoma, sans-serif; }
    body { margin: 0; min-height: 100vh; display: grid; place-items: center; background: #f3f5f8; color: #172033; }
    main { width: min(92vw, 430px); box-sizing: border-box; padding: 28px; border: 1px solid #e1e6ee; border-radius: 18px; background: #fff; box-shadow: 0 16px 48px rgba(20,35,60,.08); }
    h1 { margin: 0 0 10px; font-size: 1.25rem; }
    p { line-height: 1.9; color: #566174; }
    label { display: block; margin: 20px 0 8px; font-weight: 700; }
    input { width: 100%; box-sizing: border-box; border: 1px solid #cbd3df; border-radius: 10px; padding: 13px; direction: ltr; text-align: left; font: 14px monospace; }
    button { width: 100%; margin-top: 16px; padding: 13px; border: 0; border-radius: 10px; background: #1857a4; color: white; font-weight: 700; cursor: pointer; }
    button:disabled { opacity: .5; cursor: not-allowed; }
    #status { min-height: 3em; margin-bottom: 0; font-size: .9rem; }
    #status[data-error="true"] { color: #a42b2b; }
    .note { margin-top: 20px; font-size: .8rem; }
  </style>
</head>
<body>
  <main>
    <h1>ثبت امن کلید اتصال AI</h1>
    <p>کلید API فقط از طریق ارتباط HTTPS به سرویس ارسال و به‌صورت رمزگذاری‌شده ذخیره می‌شود. کلید را در تلگرام ارسال نکنید.</p>
    <form id="credential-form" autocomplete="off">
      <label for="credential">کلید API</label>
      <input id="credential" name="credential" type="password" autocomplete="new-password" spellcheck="false" autocapitalize="off" required maxlength="8192">
      <button id="submit-button" type="submit">ذخیره امن کلید</button>
    </form>
    <p id="status" role="status" aria-live="polite">این لینک فقط یک‌بار و برای مدت محدود قابل استفاده است.</p>
    <p class="note">پس از ذخیره موفق، مقدار کلید در صفحه پاک می‌شود. برای تغییر بعدی، لینک جدیدی از پنل ادمین بگیرید.</p>
  </main>
  <script>__SETUP_SCRIPT__</script>
</body>
</html>
"""


def _parse_public_origin(public_url: str) -> tuple[str, str]:
    if not isinstance(public_url, str) or not public_url.strip():
        raise ValueError("AI_SECRET_INTAKE_PUBLIC_URL must be an HTTPS origin")
    parsed = urlsplit(public_url.strip())
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("AI_SECRET_INTAKE_PUBLIC_URL must be an HTTPS origin without a path")
    try:
        port = parsed.port
    except ValueError:
        raise ValueError("AI_SECRET_INTAKE_PUBLIC_URL has an invalid port") from None
    # The reverse-proxy example uses the canonical Host without a port. Accept
    # the explicit default TLS port, but reject custom ports to avoid an
    # ambiguous Host/Origin comparison at the proxy boundary.
    if port not in (None, 443):
        raise ValueError("AI_SECRET_INTAKE_PUBLIC_URL must use the standard HTTPS port")
    hostname = parsed.hostname
    try:
        if ":" in hostname:
            authority = "[" + hostname.lower() + "]"
        else:
            authority = hostname.encode("idna").decode("ascii").lower()
    except UnicodeError:
        raise ValueError("AI_SECRET_INTAKE_PUBLIC_URL has an invalid hostname") from None
    origin = "https://" + authority
    return origin, authority


def build_secret_intake_url(public_url: str, token: str) -> str:
    """Build a link with the bearer token in the URL fragment, never path/query."""
    origin, _host = _parse_public_origin(public_url)
    if not isinstance(token, str) or re.fullmatch(r"[A-Za-z0-9_-]{43}", token) is None:
        raise ValueError("intake token is invalid")
    return origin + "/ai-secret/setup#" + token


def create_secret_intake_app(public_url: str) -> web.Application:
    """Create the web app. Only the exact configured HTTPS host/origin is accepted."""
    expected_origin, expected_host = _parse_public_origin(public_url)
    script_hash = base64.b64encode(hashlib.sha256(_SETUP_SCRIPT.encode("utf-8")).digest()).decode("ascii")
    csp = (
        "default-src 'none'; "
        f"script-src 'sha256-{script_hash}'; "
        "style-src 'unsafe-inline'; "
        "connect-src 'self'; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'; "
        "img-src 'none'; font-src 'none'; object-src 'none'"
    )

    @web.middleware
    async def secure_origin_middleware(request: web.Request, handler):
        # The proxy must overwrite both headers. The backend itself is loopback-only.
        forwarded_proto = request.headers.get("X-Forwarded-Proto", "").split(",", 1)[0].strip().lower()
        if request.host.lower() != expected_host or forwarded_proto != "https":
            response = web.Response(status=404, text="Not found")
        else:
            try:
                response = await handler(request)
            except web.HTTPException as exc:
                response = exc
        response.headers.update({
            "Cache-Control": "no-store, max-age=0",
            "Pragma": "no-cache",
            "Expires": "0",
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer",
            "Cross-Origin-Resource-Policy": "same-origin",
            "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
            "Content-Security-Policy": csp,
            "Strict-Transport-Security": "max-age=31536000",
        })
        return response

    async def setup_page(request: web.Request) -> web.Response:
        if request.query:
            return web.Response(status=404, text="Not found")
        html = _SETUP_HTML.replace("__SETUP_SCRIPT__", _SETUP_SCRIPT)
        return web.Response(text=html, content_type="text/html", charset="utf-8")

    async def submit_credential(request: web.Request) -> web.Response:
        # Never accept secrets or bearer tokens in query strings; proxies often
        # include request targets in access logs.
        if request.query:
            return web.Response(status=404, text="Not found")
        if request.headers.get("Origin") != expected_origin:
            return web.json_response({"message": "Request origin rejected"}, status=403)
        fetch_site = request.headers.get("Sec-Fetch-Site")
        if fetch_site is not None and fetch_site.lower() != "same-origin":
            return web.json_response({"message": "Request origin rejected"}, status=403)
        if request.content_type != "application/json":
            return web.json_response({"message": "Invalid request"}, status=415)

        authorization = request.headers.get("Authorization", "")
        scheme, separator, token = authorization.partition(" ")
        if not separator or scheme.lower() != "bearer":
            return web.json_response({"message": "Invalid or expired link"}, status=401)

        try:
            payload = await request.json()
        except web.HTTPRequestEntityTooLarge:
            return web.json_response({"message": "Request too large"}, status=413)
        except (ValueError, web.HTTPException):
            return web.json_response({"message": "Invalid request"}, status=400)
        if not isinstance(payload, dict) or set(payload) != {"credential"}:
            return web.json_response({"message": "Invalid request"}, status=400)
        credential = payload.get("credential")
        if not isinstance(credential, str):
            return web.json_response({"message": "Invalid credential"}, status=400)

        try:
            await ai_secret_intake.store_credential_from_intake(token, credential)
        except ai_secret_intake.SecretIntakeInvalidToken:
            return web.json_response({"message": "Invalid or expired link"}, status=401)
        except (ValueError, ai_secret_intake.SecretIntakeProviderNotFound):
            return web.json_response({"message": "Invalid credential or provider"}, status=400)
        except SecretStoreError:
            logger.error("AI credential intake unavailable: secret store rejected the operation")
            return web.json_response({"message": "Credential storage unavailable"}, status=503)
        except Exception as exc:
            # Do not log request data, token, credential, or exception text.
            logger.error("AI credential intake failed error_type=%s", type(exc).__name__)
            return web.json_response({"message": "Credential storage unavailable"}, status=503)
        return web.json_response({"message": "Credential stored"}, status=200)

    app = web.Application(
        client_max_size=12 * 1024,
        middlewares=[secure_origin_middleware],
    )
    app.router.add_get("/ai-secret/setup", setup_page)
    app.router.add_post("/ai-secret/submit", submit_credential)
    return app


async def start_secret_intake_server() -> web.AppRunner:
    """Start the optional intake site on loopback; aiohttp access logging is disabled."""
    if not isinstance(config.AI_SECRET_INTAKE_PORT, int) or not 1 <= config.AI_SECRET_INTAKE_PORT <= 65535:
        raise ValueError("AI_SECRET_INTAKE_PORT must be between 1 and 65535")
    application = create_secret_intake_app(config.AI_SECRET_INTAKE_PUBLIC_URL)
    runner = web.AppRunner(application, access_log=None, shutdown_timeout=2)
    await runner.setup()
    site = web.TCPSite(
        runner,
        host="127.0.0.1",
        port=config.AI_SECRET_INTAKE_PORT,
        reuse_address=True,
    )
    try:
        await site.start()
    except BaseException:
        await runner.cleanup()
        raise
    logger.info(
        "AI credential intake server listening on loopback port %s",
        config.AI_SECRET_INTAKE_PORT,
    )
    return runner
