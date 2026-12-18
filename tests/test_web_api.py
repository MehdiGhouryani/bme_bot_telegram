# tests/test_web_api.py

import ast
import sqlite3
import sys
from pathlib import Path

import pytest

from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_web.app import _read_only_connection_factory, create_app
from bme_web.settings import WebSettings


@pytest.fixture
def web_settings(tmp_path):
    data_dir = PROJECT_ROOT / "data"
    db_path = tmp_path / "medical_device.db"
    connection = sqlite3.connect(db_path)
    connection.execute(
        """CREATE TABLE information (
            name TEXT,
            photo BLOB,
            definition TEXT,
            types TEXT,
            structure TEXT,
            operation TEXT,
            related_technologies TEXT,
            advantages_disadvantages TEXT,
            safety TEXT
        )"""
    )
    connection.execute(
        """INSERT INTO information
           (name, photo, definition, types, structure, operation,
            related_technologies, advantages_disadvantages, safety)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            "xray",
            b"\xff\xd8\xffjpeg-data",
            "X-ray imaging equipment",
            "نوع دستگاه",
            "ساختار دستگاه",
            "عملکرد دستگاه",
            "تکنولوژی",
            "مزایا و معایب",
            "ایمنی",
        ),
    )
    connection.commit()
    connection.close()

    return WebSettings(
        project_root=tmp_path,
        data_dir=data_dir,
        equipment_db_path=db_path,
        users_db_path=tmp_path / "users.db",
        docs_enabled=True,
    )


def test_public_health_endpoints_report_live_and_ready(web_settings):
    with TestClient(create_app(web_settings)) as client:
        assert client.get("/api/v1/health/live").json() == {"status": "ok"}
        assert client.get("/api/v1/health/ready").json() == {"status": "ready"}


def test_equipment_categories_and_search_use_shared_catalogue(web_settings):
    with TestClient(create_app(web_settings)) as client:
        categories = client.get("/api/v1/equipment/categories").json()["items"]
        imaging = next(item for item in categories if item["id"] == "imaging_devices")
        assert imaging["label"] == "رادیولوژی و تصویربرداری مقطعی"
        assert imaging["device_count"] == 1

        result = client.get("/api/v1/equipment", params={"q": "Xray"}).json()
        assert result["total"] == 1
        assert result["items"][0]["id"] == "xray"
        assert result["items"][0]["category_id"] == "imaging_devices"


def test_equipment_list_supports_category_filter_and_pagination(web_settings):
    with TestClient(create_app(web_settings)) as client:
        response = client.get(
            "/api/v1/equipment",
            params={"category_id": "imaging_devices", "page": 1, "page_size": 1},
        )
        assert response.status_code == 200
        assert response.json()["total"] == 1
        assert response.json()["page_size"] == 1


def test_equipment_detail_and_image_are_separate_public_resources(web_settings):
    with TestClient(create_app(web_settings)) as client:
        detail = client.get("/api/v1/equipment/xray")
        assert detail.status_code == 200
        body = detail.json()
        assert body["device_id"] == "xray"
        assert body["label"] == "Xray"
        assert body["has_image"] is True
        assert body["image_url"] == "/api/v1/equipment/xray/image"
        assert body["fields"]["definition"] == "X-ray imaging equipment"

        image = client.get(body["image_url"])
        assert image.status_code == 200
        assert image.headers["content-type"] == "image/jpeg"
        assert image.headers["x-content-type-options"] == "nosniff"
        assert image.content == b"\xff\xd8\xffjpeg-data"


def test_unknown_equipment_category_and_image_return_not_found(web_settings):
    with TestClient(create_app(web_settings)) as client:
        assert client.get("/api/v1/equipment/not-a-device").status_code == 404
        assert client.get("/api/v1/equipment/not-a-device/image").status_code == 404
        assert client.get(
            "/api/v1/equipment",
            params={"category_id": "not-a-category"},
        ).status_code == 404


def test_education_endpoints_serve_existing_json_content(web_settings):
    with TestClient(create_app(web_settings)) as client:
        faq = client.get("/api/v1/education/faq")
        components = client.get("/api/v1/education/components")

        assert faq.status_code == 200
        assert set(faq.json()) == {"page1", "page2"}
        assert components.status_code == 200
        assert len(components.json()["sensors"]) == 10
        assert len(components.json()["components"]) == 10


def test_api_validates_pagination_and_search_lengths(web_settings):
    with TestClient(create_app(web_settings)) as client:
        assert client.get("/api/v1/equipment", params={"page": 0}).status_code == 422
        assert client.get("/api/v1/equipment", params={"page_size": 101}).status_code == 422
        assert client.get("/api/v1/equipment", params={"q": "x" * 121}).status_code == 422


@pytest.mark.asyncio
async def test_web_equipment_database_connection_is_read_only(web_settings):
    connection_factory = _read_only_connection_factory(web_settings.equipment_db_path)

    async with connection_factory() as connection:
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            await connection.execute(
                "UPDATE information SET definition = 'changed' WHERE name = 'xray'"
            )


def test_api_does_not_start_when_reference_equipment_database_is_missing(tmp_path):
    settings = WebSettings(
        project_root=tmp_path,
        data_dir=PROJECT_ROOT / "data",
        equipment_db_path=tmp_path / "missing.db",
        users_db_path=tmp_path / "users.db",
        docs_enabled=False,
    )
    with pytest.raises(sqlite3.OperationalError):
        with TestClient(create_app(settings)):
            pass


def test_web_adapter_does_not_import_telegram_bot_modules():
    source = (PROJECT_ROOT / "src" / "bme_web" / "app.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported_modules = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_modules.append(node.module)

    assert not any(
        module.split(".", 1)[0] in {"bme_bot", "telegram"}
        for module in imported_modules
    )



def test_web_responses_include_request_id_and_security_headers(web_settings):
    with TestClient(create_app(web_settings)) as client:
        response = client.get(
            "/api/v1/health/live",
            headers={"X-Request-ID": "frontend-request-42"},
        )

    assert response.status_code == 200
    assert response.headers["x-request-id"] == "frontend-request-42"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert "microphone=()" in response.headers["permissions-policy"]


def test_web_replaces_malformed_request_id_with_safe_generated_value(web_settings):
    import re

    with TestClient(create_app(web_settings)) as client:
        response = client.get(
            "/api/v1/health/live",
            headers={"X-Request-ID": "bad request id"},
        )

    generated_id = response.headers["x-request-id"]
    assert generated_id != "bad request id"
    assert re.fullmatch(r"[a-f0-9]{32}", generated_id)


def test_web_request_logging_never_includes_query_string_or_request_id_secrets(
    web_settings,
    caplog,
):
    import logging

    secret = "private-polling-token-value-12345678901234567890"
    with caplog.at_level(logging.INFO, logger="bme_web.middleware"):
        with TestClient(create_app(web_settings)) as client:
            response = client.get(
                "/api/v1/auth/telegram/link/status",
                params={"request_id": secret},
            )

    assert response.status_code == 503
    assert secret not in caplog.text
    assert "request_id=" in caplog.text
    assert "/api/v1/auth/telegram/link/status" in caplog.text


def test_readiness_tracks_catalog_loss_and_recovery(web_settings):
    path = web_settings.equipment_db_path
    with TestClient(create_app(web_settings)) as client:
        moved = path.rename(path.with_suffix(".offline"))
        response = client.get("/api/v1/health/ready")
        assert response.status_code == 503 and str(path) not in response.text
        assert not path.exists()
        assert client.get("/api/v1/health/live").status_code == 200
        moved.rename(path)
        client.app.state.probe_until = 0
        assert client.get("/api/v1/health/ready").status_code == 200


@pytest.mark.asyncio
async def test_concurrent_catalog_reads_share_only_inflight_ids(monkeypatch):
    import asyncio
    from bme_web.catalog import WebCatalogRepository, SQLiteEquipmentRepository

    calls = []
    gate = asyncio.Event()

    async def read(self, ids, *, search=None):
        calls.append(search)
        await gate.wait()
        return set(ids)

    monkeypatch.setattr(SQLiteEquipmentRepository, "find_existing_device_ids", read)
    repo = WebCatalogRepository(lambda: None, ["definition"])
    batch = [asyncio.create_task(repo.find_existing_device_ids(["xray"])) for _ in range(3)]
    await asyncio.sleep(0)
    batch[0].cancel()
    gate.set()
    with pytest.raises(asyncio.CancelledError):
        await batch[0]
    (await batch[1]).clear()
    assert await batch[2] == {"xray"}
    assert calls == [None]
    assert await repo.find_existing_device_ids(["xray"]) == {"xray"}
    assert calls == [None, None]
