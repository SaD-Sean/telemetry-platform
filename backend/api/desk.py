"""Standalone research desk. Legacy workspaces retain their own routes and assets."""
import asyncio
import json
from hashlib import sha256

from fastapi import HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from backend.core import STATIC
from backend.offline.review import review
from backend.offline.runner import Window, series


def register(app, catalog):
    root = STATIC / "desk"
    digest = sha256()
    for asset in sorted(root.iterdir()):
        if asset.suffix in {".js", ".css", ".html"}:
            digest.update(asset.name.encode())
            digest.update(asset.read_bytes())
    assets = "/desk/build-" + digest.hexdigest()[:16]
    app.mount(assets, StaticFiles(directory=root), name="desk-assets")
    library = catalog.library
    slots = asyncio.Semaphore(2)

    @app.get("/desk/", include_in_schema=False)
    def page():
        html = (root / "index.html").read_text("utf-8").replace("/DESK_BUILD/", assets + "/")
        return HTMLResponse(html, headers={"Cache-Control": "no-store"})

    @app.get("/api/desk/summary")
    async def summary():
        rows = catalog.db.execute(
            """SELECT p.id,p.created,COUNT(r.id) AS rounds,MAX(r.created) AS latest
               FROM projects p LEFT JOIN offline_runs r ON p.id=r.project
               GROUP BY p.id"""
        )
        return {r["id"]: dict(r) for r in rows}

    async def read_index(key, window=None):
        info = library.info(key)
        folder = library.root / info["id"]
        try:
            index = await asyncio.to_thread(lambda: json.loads((folder / "index.json").read_text("utf-8")))
        except OSError as exc:
            raise HTTPException(404, "数据集索引不可用") from exc
        if window:
            try:
                window.validate_range(info, index)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
        return info, folder, index

    @app.get("/api/datasets/{key}/explore")
    async def explore(key: str):
        info, _, index = await read_index(key)
        return dict(dataset=info, **index)

    @app.post("/api/datasets/{key}/wave")
    async def wave(key: str, window: Window):
        if len(window.channels) != 1:
            raise HTTPException(422, "一次读取一个通道")
        async with slots:
            _, folder, _ = await read_index(key, window)
            path = folder / "channels" / (window.channels[0] + ".parquet")
            return await asyncio.to_thread(series, path, window)

    @app.post("/projects/{pid}/api/offline/runs/{rid}/window")
    async def local_evaluation(pid: str, rid: str, window: Window):
        async with slots:
            binding = library.binding(pid)
            if not binding:
                raise HTTPException(404, "没有绑定的数据集")
            info, _, index = await read_index(binding["id"], window)
            run = next((r for r in library.history(pid) if r["id"] == rid), None)
            if not run or run["state"] != "completed":
                raise HTTPException(404, "找不到已完成轮次")
            selected = [n for n in window.channels if n in run["channels"]]
            folder = catalog.store_path(pid) / "offline" / run["id"]
            try:
                return await asyncio.to_thread(
                    review, folder, dict(run, channels=selected), index,
                    bool(info.get("labels_complete")), window=window,
                )
            except OSError as exc:
                raise HTTPException(409, "无法读取该轮评分") from exc
