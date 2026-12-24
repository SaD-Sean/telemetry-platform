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
