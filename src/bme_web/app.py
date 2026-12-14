# src/bme_web/app.py
#
# StudentsBME HTTP adapter. Equipment and education remain read-only;
# authentication writes are isolated to the dedicated users.db repository.

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote, urlsplit
import sqlite3
import time

import aiosqlite
from fastapi import APIRouter, FastAPI, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from fastapi.responses import JSONResponse

from studentsbme.application.equipment_catalog import EquipmentCatalogService
from studentsbme.catalog.equipment_tree import get_allowed_actions, load_equipment_tree
from studentsbme.content.json_loader import load_json_file
from studentsbme.infrastructure.sqlite_equipment_repository import SQLiteEquipmentRepository
from studentsbme.infrastructure.sqlite_web_auth_repository import SQLiteWebAuthRepository
from studentsbme.application.web_auth import WebAuthNotConfigured, WebAuthService

from .middleware import RequestContextMiddleware
from .settings import WebSettings


SESSION_COOKIE_NAME = "studentsbme_session"


class LinkCompleteRequest(BaseModel):
    request_id: str = Field(min_length=40, max_length=48, pattern=r"^[A-Za-z0-9_-]{40,48}$")


def _writable_connection_factory(database_path: Path):
    """Create a writable users.db connection; called only by auth endpoints."""
    path = database_path.resolve()

    def connect():
        return aiosqlite.connect(str(path), timeout=10)

    return connect


def _require_same_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    host = request.headers.get("host")
    if not origin or not host:
        raise HTTPException(status_code=403, detail="same-origin request required")
    parsed = urlsplit(origin)
    if (
        parsed.scheme != request.url.scheme
        or parsed.scheme not in {"http", "https"}
        or parsed.netloc.lower() != host.lower()
    ):
        raise HTTPException(status_code=403, detail="cross-origin request rejected")


def _require_auth_enabled(request: Request) -> WebAuthService:
    if not getattr(request.app.state, "auth_enabled", False):
        raise HTTPException(status_code=503, detail="Telegram sign-in is not configured")
    return request.app.state.web_auth


def _read_only_connection_factory(database_path: Path):
    """Create fresh read-only SQLite connections; never create a missing DB."""
    uri = f"{database_path.resolve().as_uri()}?mode=ro"

    def connect():
        return aiosqlite.connect(uri, uri=True, timeout=10)

    return connect


def create_app(settings: WebSettings | None = None) -> FastAPI:
    config = settings or WebSettings.from_env()

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        tree_path = config.data_dir / "equipment_menu.json"
        faq_path = config.data_dir / "faq_content.json"
        components_path = config.data_dir / "sensors_components.json"

        tree = load_equipment_tree(tree_path)
        faq = load_json_file(faq_path)
        components = load_json_file(components_path)
        connection_factory = _read_only_connection_factory(config.equipment_db_path)

        # Fail startup if the reference DB is missing, unreadable, or corrupt.
        async with connection_factory() as connection:
            async with connection.execute("SELECT 1") as cursor:
                await cursor.fetchone()

        repository = SQLiteEquipmentRepository(
            connection_factory,
            get_allowed_actions(tree),
        )
        application.state.settings = config
        application.state.equipment_catalog = EquipmentCatalogService(tree, repository)
        application.state.faq_content = faq
        application.state.education_components = components

        auth_repository = SQLiteWebAuthRepository(
            _writable_connection_factory(config.users_db_path)
        )
        auth_enabled = False
        if config.telegram_bot_username and config.users_db_path.is_file():
            try:
                auth_enabled = await auth_repository.is_schema_ready()
            except sqlite3.Error:
                auth_enabled = False
        application.state.web_auth_repository = auth_repository
        application.state.web_auth = WebAuthService(
            auth_repository,
            bot_username=config.telegram_bot_username,
            link_ttl_seconds=config.auth_link_ttl_seconds,
            session_ttl_seconds=config.session_ttl_seconds,
        )
        application.state.auth_enabled = auth_enabled
        application.state.ready = True
        try:
            yield
        finally:
            application.state.ready = False

    application = FastAPI(
        title="StudentsBME API",
        version="1.0.0",
        docs_url="/docs" if config.docs_enabled else None,
        redoc_url="/redoc" if config.docs_enabled else None,
        openapi_url="/openapi.json" if config.docs_enabled else None,
        lifespan=lifespan,
    )
    application.add_middleware(RequestContextMiddleware)
    router = APIRouter(prefix="/api/v1")

    @router.get("/health/live")
    async def health_live():
        return {"status": "ok"}

    @router.get("/health/ready")
    async def health_ready(request: Request):
        if not getattr(request.app.state, "ready", False):
            raise HTTPException(status_code=503, detail="service is not ready")
        return {"status": "ready"}

    @router.get("/equipment/categories")
    async def equipment_categories(request: Request):
        categories = await request.app.state.equipment_catalog.list_categories()
        return {"items": categories}

    @router.get("/equipment")
    async def list_equipment(
        request: Request,
        q: str | None = Query(default=None, max_length=120),
        category_id: str | None = Query(default=None, min_length=1, max_length=128),
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=20, ge=1, le=100),
    ):
        catalog = request.app.state.equipment_catalog
        if category_id is not None and category_id not in {
            category["id"] for category in await catalog.list_categories()
        }:
            raise HTTPException(status_code=404, detail="equipment category not found")
        result = await catalog.list_equipment(
            search=q,
            category_id=category_id,
            page=page,
            page_size=page_size,
        )
        return {
            "items": result.items,
            "total": result.total,
            "page": result.page,
            "page_size": result.page_size,
        }

    @router.get("/equipment/{device_id}")
    async def equipment_detail(device_id: str, request: Request):
        detail = await request.app.state.equipment_catalog.get_equipment(device_id)
        if detail is None:
            raise HTTPException(status_code=404, detail="equipment not found")
        return {
            "device_id": detail.device_id,
            "label": detail.label,
            "category_id": detail.category_id,
            "category_path": list(detail.category_path),
            "fields": detail.fields,
            "has_image": detail.has_image,
            "image_media_type": detail.image_media_type,
            "image_url": (
                f"/api/v1/equipment/{quote(device_id, safe='')}/image"
                if detail.has_image else None
            ),
        }

    @router.get("/equipment/{device_id}/image")
    async def equipment_image(device_id: str, request: Request):
        image = await request.app.state.equipment_catalog.get_equipment_image(device_id)
        if image is None:
            raise HTTPException(status_code=404, detail="equipment image not found")
        return Response(
            content=image.content,
            media_type=image.media_type,
            headers={
                "Cache-Control": "public, max-age=3600, stale-while-revalidate=86400",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.post("/auth/telegram/link/start")
    async def start_telegram_link(request: Request):
        _require_same_origin(request)
        auth_service = _require_auth_enabled(request)
        await request.app.state.web_auth_repository.cleanup_expired(int(time.time()))
        try:
            result = await auth_service.start_link()
        except WebAuthNotConfigured as exc:
            raise HTTPException(status_code=503, detail="Telegram sign-in is not configured") from exc
        return JSONResponse(
            content={
                "request_id": result.request_id,
                "deep_link": result.deep_link,
                "expires_at": result.expires_at,
            },
            headers={"Cache-Control": "no-store"},
        )

    @router.get("/auth/telegram/link/status")
    async def telegram_link_status(
        request: Request,
        request_id: str = Query(min_length=40, max_length=48, pattern=r"^[A-Za-z0-9_-]{40,48}$"),
    ):
        auth_service = _require_auth_enabled(request)
        status = await auth_service.get_link_status(request_id)
        return JSONResponse(
            content={"status": status},
            headers={"Cache-Control": "no-store"},
        )

    @router.post("/auth/telegram/link/complete")
    async def complete_telegram_link(
        payload: LinkCompleteRequest,
        request: Request,
        response: Response,
    ):
        _require_same_origin(request)
        auth_service = _require_auth_enabled(request)
        session = await auth_service.complete_link(payload.request_id)
        if session is None:
            raise HTTPException(
                status_code=409,
                detail="Telegram account has not confirmed this link or the request expired",
            )
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=session.session_token,
            max_age=config.session_ttl_seconds,
            httponly=True,
            secure=config.cookie_secure,
            samesite="lax",
            path="/",
        )
        response.headers["Cache-Control"] = "no-store"
        return {"user_id": session.user_id, "expires_at": session.expires_at}

    @router.get("/auth/me")
    async def current_web_session(request: Request, response: Response):
        auth_service = _require_auth_enabled(request)
        session_token = request.cookies.get(SESSION_COOKIE_NAME)
        if not session_token:
            raise HTTPException(status_code=401, detail="authentication required")
        session = await auth_service.get_session(session_token)
        if session is None:
            response.delete_cookie(
                key=SESSION_COOKIE_NAME,
                path="/",
                httponly=True,
                secure=config.cookie_secure,
                samesite="lax",
            )
            response.status_code = 401
            response.headers["Cache-Control"] = "no-store"
            return {"detail": "session expired or revoked"}
        response.headers["Cache-Control"] = "no-store"
        return {"user_id": session.user_id, "expires_at": session.expires_at}

    @router.post("/auth/logout")
    async def logout_web_session(request: Request, response: Response):
        _require_same_origin(request)
        auth_service = _require_auth_enabled(request)
        session_token = request.cookies.get(SESSION_COOKIE_NAME)
        if session_token:
            await auth_service.logout(session_token)
        response.delete_cookie(
            key=SESSION_COOKIE_NAME,
            path="/",
            httponly=True,
            secure=config.cookie_secure,
            samesite="lax",
        )
        response.headers["Cache-Control"] = "no-store"
        return {"ok": True}

    @router.get("/education/faq")
    async def education_faq(request: Request):
        return request.app.state.faq_content

    @router.get("/education/components")
    async def education_components(request: Request):
        return request.app.state.education_components

    application.include_router(router)
    return application


app = create_app()

__all__ = ["app", "create_app"]
