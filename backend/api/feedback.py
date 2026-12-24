"""Workspace-scoped proxy. Feedback gets no database path or browser-supplied project."""
import asyncio
import os
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import ProxyHandler, build_opener, Request as Outbound

from fastapi import HTTPException, Request, Response

ASSETS = {"workspace.js": "text/javascript",
          "index.js": "text/javascript", "chart.js": "text/javascript",
          "view.html": "text/html", "feedback.css": "text/css"}


def fetch(url, path, mime, method="GET"):
    try:
        with build_opener(ProxyHandler({})).open(Outbound(url + path, method=method), timeout=45) as response:
            body = response.read()
    except HTTPError as exc:
        raise HTTPException(503 if exc.code == 503 else 502, "反馈服务暂不可用") from exc
    except OSError as exc:
        raise HTTPException(503, "反馈服务连接失败") from exc
    return Response(body, media_type=mime, headers={"Cache-Control": "no-store",
                                                    "X-Content-Type-Options": "nosniff"})


def register(app, project_id):
    url = os.getenv("FEEDBACK_URL", "").rstrip("/")
    if not url:
        return

    @app.get("/static/apps/feedback/{asset}", include_in_schema=False)
    @app.get("/static/feedback/{asset}", include_in_schema=False)
    async def frontend(asset: str):
        if asset not in ASSETS:
            raise HTTPException(404)
        return await asyncio.to_thread(fetch, url, "/frontend/" + asset, ASSETS[asset])

    @app.get("/api/feedback/results")
    async def results(request: Request, evaluation_id: str | None = None):
        query = request.query_params
        if (set(query) - {"evaluation_id"} or len(query.getlist("evaluation_id")) > 1
                or (evaluation_id is not None and not 0 < len(evaluation_id) <= 128)):
            raise HTTPException(400, "无效的评估查询")
        params = {"project": project_id or "legacy"}
        if evaluation_id:
            params["evaluation_id"] = evaluation_id
        # The agent calls back into the read API. Keep the event loop available.
        return await asyncio.to_thread(fetch, url, "/api/feedback/results?" + urlencode(params),
                                       "application/json")

    @app.post("/api/feedback/optimize")
    async def optimize(request: Request, evaluation_id: str, channel: str | None = None):
        action = request.headers.get("x-feedback-action")
        if (action not in ("preview", "deepseek") or
                set(request.query_params) - {"evaluation_id", "channel"}
                or len(request.query_params.getlist("channel")) > 1
                or (channel is not None and (not channel.strip() or len(channel) > 256)) or
                len(request.query_params.getlist("evaluation_id")) != 1 or
                not 0 < len(evaluation_id) <= 128):
            raise HTTPException(400, "请从当前实验选择一条评估记录")
        params = urlencode({"project": project_id or "legacy", "evaluation_id": evaluation_id})
        if channel:
            params += "&" + urlencode({"channel": channel})
        if action == "deepseek":
            params += "&mode=deepseek"
        return await asyncio.to_thread(fetch, url, "/api/feedback/optimize?" + params,
                                       "application/json", "POST")
