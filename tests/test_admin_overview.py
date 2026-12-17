import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))

import sqlite3
from dataclasses import replace

from fastapi.testclient import TestClient

from bme_web.app import create_app
from studentsbme.infrastructure.admin_overview import FEATURES
from test_web_auth_api import login_web_client, make_auth_settings


def prepare(tmp_path):
    settings = replace(make_auth_settings(tmp_path), main_admin_id="42")
    with sqlite3.connect(settings.users_db_path) as db:
        db.execute("ALTER TABLE users ADD COLUMN username TEXT")
        db.execute("ALTER TABLE users ADD COLUMN joined_at TEXT")
        db.execute("ALTER TABLE users ADD COLUMN last_seen_at TEXT")
        db.execute("UPDATE users SET username='test_user' WHERE user_id=42")
        db.execute("INSERT INTO users(user_id,username,is_banned) VALUES (43,'second',1)")
        db.execute("INSERT INTO feature_usage(user_id,feature,timestamp) VALUES (42,'ocr',datetime('now'))")
        for name in FEATURES:
            db.execute(f"CREATE TABLE IF NOT EXISTS {name}_usage(user_id INTEGER,request_count INTEGER,last_request_date TEXT)")
        db.execute("INSERT INTO ocr_usage VALUES (42,3,'2026-01-01')")
    return settings


def test_admin_views_authorization_search_and_usage(tmp_path):
    settings = prepare(tmp_path)
    with TestClient(create_app(settings)) as client:
        assert client.get('/api/v1/admin/users').status_code == 401
        login_web_client(client, settings)
        overview = client.get('/api/v1/admin/overview')
        assert overview.status_code == 200 and overview.headers['cache-control'] == 'no-store'
        assert overview.json()['users'] == 2 and overview.json()['banned'] == 1
        assert overview.json()['usage'] == [{'feature': 'ocr', 'count': 1}]
        assert client.get('/api/v1/admin/users?q=42').json()['items'][0]['username'] == 'test_user'
        assert client.get('/api/v1/admin/users?q=test_').json()['items'][0]['id'] == 42
        assert client.get('/api/v1/admin/users?q=%25').json()['items'] == []
        assert client.get('/api/v1/admin/users/42/usage').json()['ocr']['count'] == 3
        assert client.get('/api/v1/admin/users/999/usage').status_code == 404
        assert client.get('/api/v1/admin/overview?days=91').status_code == 422


def test_non_admin_and_incomplete_schema_fail_closed(tmp_path):
    settings = replace(prepare(tmp_path), main_admin_id='99', admin_ids=())
    with TestClient(create_app(settings)) as client:
        login_web_client(client, settings)
        assert client.get('/api/v1/admin/users').status_code == 403
    settings = replace(settings, main_admin_id='42')
    with sqlite3.connect(settings.users_db_path) as db:
        db.execute('DROP TABLE feature_usage')
    with TestClient(create_app(settings)) as client:
        login_web_client(client, settings)
        assert client.get('/api/v1/admin/overview').status_code == 503
