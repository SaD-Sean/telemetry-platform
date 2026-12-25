from hashlib import sha256
import mimetypes
import re

from fastapi import HTTPException
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

from backend.core import STATIC
from backend.simulation.client import fetch


ASSETS = {
    "algorithms.css": "detectors/algorithms.css",
    "algorithms.html": "detectors/algorithms.html",
    "algorithms.js": "detectors/algorithms.js",
    "apps/configs/index.js": "configs/index.js",
    "apps/data/index.js": "data/index.js",
    "apps/feedback/index.js": "feedback/index.js",
    "dashboard.js": "shell/dashboard.js",
    "index.html": "shell/index.html",
    "portal.js": "shell/portal.js",
    "projects.html": "projects/projects.html",
    "projects.js": "projects/projects.js",
    "style.css": "shell/style.css",
}


def offline_assets():
    # A query string on the entry point is not inherited by ES module imports.
    # Put the entire offline dependency graph under one content-derived directory.
    names = {"dashboard.js", "portal.js", "datasets/common.js", "datasets/style.css"}
    names.update("offline/" + p.name for p in (STATIC / "offline").iterdir() if p.suffix in {".js", ".css"})
    digest = sha256()
    for name in sorted(names):
        digest.update(name.encode())
        digest.update(sha256((STATIC / ASSETS.get(name, name)).read_bytes()).digest())
    return "workbench-" + digest.hexdigest()[:16], frozenset(names)


OFFLINE_BUILD, OFFLINE_FILES = offline_assets()


class PlatformFiles(StaticFiles):
    """Keep historical asset URLs valid for bookmarks and cached modules."""

    async def get_response(self, path, scope):
        prefix, _, asset = path.partition("/")
        if prefix.startswith("workbench-"):
            if prefix != OFFLINE_BUILD or asset not in OFFLINE_FILES:
                raise HTTPException(404)
            path = asset
        response = await super().get_response(ASSETS.get(path, path), scope)
        if path in OFFLINE_FILES:
            response.headers["Cache-Control"] = "no-cache"
        return response


def register_frontend(app, project_id, offline=False):
    @app.get("/static/apps/simulation/{asset}", include_in_schema=False)
    def simulation_asset(asset: str):
        if not re.fullmatch(r"[A-Za-z0-9_-]+[.](?:js|css|html|svg|png|woff2)", asset):
            raise HTTPException(404)
        return Response(fetch("/frontend/" + asset), media_type=mimetypes.guess_type(asset)[0],
                        headers={"Cache-Control": "no-cache"})

    app.mount("/static", PlatformFiles(directory=STATIC), name="static")

    @app.get("/", include_in_schema=False)
    def index():
        html = (STATIC / "shell" / "index.html").read_text(encoding="utf-8")
        if project_id:
            html = html.replace("<body>", f'<body data-project="{project_id}">')
        if offline:
            html = html.replace("<body ", '<body data-mode="offline" ').replace("仿真智能体","离线数据集")
            html = html.replace('"/static/dashboard.js"', f'"/static/{OFFLINE_BUILD}/dashboard.js"')
            html = html.replace("正在加载仿真服务…","").replace("tab-simulation","tab-offline")
        assets = {"style.css": STATIC / "shell" / "style.css", "dashboard.js": STATIC / "shell" / "dashboard.js"}
        for name, path in assets.items():
            version = sha256(path.read_bytes()).hexdigest()[:16]
            html = html.replace(f'"/static/{name}"', f'"/static/{name}?v={version}"')
        return HTMLResponse(html, headers={"Cache-Control": "no-cache"})
