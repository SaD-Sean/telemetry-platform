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


class PlatformFiles(StaticFiles):
    """Keep historical asset URLs valid for bookmarks and cached modules."""

    async def get_response(self, path, scope):
        return await super().get_response(ASSETS.get(path, path), scope)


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
            html = html.replace("正在加载仿真服务…","").replace("tab-simulation","tab-offline")
        assets = {"style.css": STATIC / "shell" / "style.css", "dashboard.js": STATIC / "shell" / "dashboard.js"}
        for name, path in assets.items():
            version = sha256(path.read_bytes()).hexdigest()[:16]
            html = html.replace(f'"/static/{name}"', f'"/static/{name}?v={version}"')
        return HTMLResponse(html, headers={"Cache-Control": "no-cache"})
