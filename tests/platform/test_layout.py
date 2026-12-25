"""Public launcher and static URL compatibility across the directory migration."""

import asyncio

from backend.app import app
from backend.api.frontend import PlatformFiles
from backend.core import DEFAULT_RUN_DIR, ROOT
from tools.websocket.__main__ import demo_peer


def test_default_data_location_and_demo_entry():
    assert DEFAULT_RUN_DIR == ROOT / "runs"
    assert asyncio.iscoroutinefunction(demo_peer)


def test_legacy_asset_urls():
    async def check():
        expected = {
            "shell": ("index.html", "dashboard.js", "portal.js", "style.css"),
            "projects": ("projects.html", "projects.js"),
            "detectors": ("algorithms.html", "algorithms.js", "algorithms.css"),
        }
        pairs = [(name, f"{folder}/{name}") for folder, names in expected.items() for name in names]
        pairs.extend((f"apps/{key}/index.js", f"{key}/index.js") for key in ("configs", "data", "feedback"))
        files = next(route.app for route in app.routes if route.name == "static")
        assert isinstance(files, PlatformFiles)
        scope = {"type": "http", "method": "GET", "headers": []}
        for old, new in pairs:
            legacy = await files.get_response(old, scope)
            current = await files.get_response(new, scope)
            assert legacy.status_code == current.status_code == 200
            assert legacy.path == current.path
        assert (await files.get_response("evaluator/index.js", scope)).status_code == 200

    asyncio.run(check())


def test_offline_module_version_tracks_dependencies(tmp_path, monkeypatch):
    from shutil import copytree
    from backend.api import frontend

    static = tmp_path / "frontend"
    copytree(frontend.STATIC, static)
    monkeypatch.setattr(frontend, "STATIC", static)
    original, assets = frontend.offline_assets()
    assert original == frontend.OFFLINE_BUILD
    for name in ("offline/chart.js", "datasets/common.js", "offline/style.css", "portal.js"):
        assert name in assets
        path = static / frontend.ASSETS.get(name, name)
        path.write_bytes(path.read_bytes() + b"\n")
        changed, _ = frontend.offline_assets()
        assert changed != original
        original = changed


def test_offline_assets_share_one_versioned_root():
    from fastapi import FastAPI
    from test_projects import request
    from backend.api.frontend import OFFLINE_BUILD, OFFLINE_FILES, register_frontend

    async def check():
        app = FastAPI()
        register_frontend(app, "example", offline=True)
        prefix = f"/static/{OFFLINE_BUILD}/"
        status, html = await request(app, "/")
        assert status == 200 and (prefix + "dashboard.js").encode() in html
        files = next(route.app for route in app.routes if route.name == "static")
        scope = {"type": "http", "method": "GET", "headers": []}
        for name in OFFLINE_FILES:
            response = await files.get_response(f"{OFFLINE_BUILD}/{name}", scope)
            assert response.status_code == 200
            assert response.headers["cache-control"] == "no-cache"
            assert response.path == (await files.get_response(name, scope)).path
        assert (await request(app, "/static/workbench-old/offline/chart.js"))[0] == 404
        assert (await request(app, prefix + "shell/index.html"))[0] == 404
        online = FastAPI()
        register_frontend(online, "other")
        assert b"/static/dashboard.js?v=" in (await request(online, "/"))[1]

    asyncio.run(check())
