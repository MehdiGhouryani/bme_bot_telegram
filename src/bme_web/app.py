# src/bme_web/app.py
#
# Public, read-only StudentsBME API. Authentication and write endpoints are
# intentionally absent from this first slice; they will be added after the
# versioned users.db migration and Telegram-link flow are in place.

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

import aiosqlite
from fastapi import APIRouter, FastAPI, HTTPException, Query, Request, Response

from studentsbme.application.equipment_catalog import EquipmentCatalogService
from studentsbme.catalog.equipment_tree import get_allowed_actions, load_equipment_tree
from studentsbme.content.json_loader import load_json_file
from studentsbme.infrastructure.sqlite_equipment_repository import SQLiteEquipmentRepository

from .settings import WebSettings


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
