"""Feedback reads full-resolution evidence and posts immutable suggestions over HTTP."""

import asyncio
import json
import os
import secrets
import time
from urllib.parse import urlencode
from uuid import uuid4

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field

from backend.api.feedback import fetch
from backend.offline.official import compute
from backend.offline.runner import Window, batches


class Replay(BaseModel):
    channel: str
    spans: list[tuple[int, int]] = Field(max_length=100000)


def check_key(request):
    key = os.getenv("FEEDBACK_HISTORY_KEY")
    if not key or not secrets.compare_digest(
        key.encode(), request.headers.get("x-feedback-key", "").encode()
    ):
        raise HTTPException(403, "仅反馈服务可写入")


def rows(raw, result, window):
    def read(path):
        for b in batches(path, window):
            yield from zip(*(a.to_pylist() for a in b.columns))

    records = []
    for x, y in zip(read(raw), read(result), strict=True):
        if x[0] != y[0]:
            raise ValueError("波形与判定时间不符")
        if len(records) == 8192:
            return dict(rows=records, next_ns=str(x[0]))
        records.append([str(x[0]), x[1], y[1], y[2], y[3], y[4]])
    return dict(rows=records, next_ns=None)


def register(app, catalog, load):
    root = "/projects/{pid}/api/offline"
    prefix = root + "/runs/{rid}"
    lib = catalog.library

    def selected(pid, rid, channel):
        catalog.row(pid)
        r = next((r for r in lib.history(pid) if r["id"] == rid), None)
        if (
            not r
            or r["state"] != "completed"
            or r.get("evaluation_state") != "completed"
            or channel not in r["channels"]
        ):
            raise HTTPException(409, "请选择已完成评估的轮次和通道")
        return r

    @app.get(prefix + "/samples")
    async def samples(
        pid: str, rid: str, channel: str, start_ns: int | None = None, end_ns: int | None = None
    ):
        run = selected(pid, rid, channel)
        folder = lib.root / run["dataset_version_id"]
        lower = int(run.get("input_starts", {}).get(channel, run["start_ns"]))
        upper = int(run["end_ns"])
        w = Window(
            channels=[channel],
            start_ns=max(lower, start_ns if start_ns is not None else lower),
            end_ns=min(upper, end_ns if end_ns is not None else upper),
        )
        if w.start_ns >= w.end_ns:
            raise HTTPException(422, "请求范围与检测输入不相交")
        return await asyncio.to_thread(
            rows,
            folder / "channels" / (channel + ".parquet"),
            catalog.store_path(pid) / "offline" / rid / (channel + ".parquet"),
            w,
        )

    @app.post(prefix + "/replay")
    async def replay(pid: str, rid: str, body: Replay, request: Request):
        check_key(request)
        run = selected(pid, rid, body.channel)
        info, _, index = await load(pid)
        if any(a > b or i and a <= body.spans[i - 1][1] for i, (a, b) in enumerate(body.spans)):
            raise HTTPException(422, "告警区间重复或无序")
        report = await asyncio.to_thread(
            compute,
            catalog.store_path(pid) / "offline" / rid,
            dict(run, channels=[body.channel]),
            index,
            info.get("labels_complete"),
            replay=body.spans,
        )
        return report["metrics"]

    @app.get(root + "/feedback")
    async def history(pid: str):
        catalog.row(pid)
        records = []
        for row in lib.db.execute(
            "SELECT * FROM offline_feedback WHERE project=? ORDER BY created DESC", (pid,)
        ):
            item = dict(row)
            item["payload"] = json.loads(item["payload"])
            records.append(item)
        return {"items": records}

    @app.post(prefix + "/feedback")
    async def submit(pid: str, rid: str, channel: str, request: Request):
        check_key(request)
        run = selected(pid, rid, channel)
        body = await request.json()
        if (
            not isinstance(body, dict)
            or body.get("kind") not in ("diagnosis", "optimization")
            or body.get("config_id") != run.get("config_id")
        ):
            raise HTTPException(409, "反馈与实际配置不符")
        key = uuid4().hex
        if body["kind"] == "diagnosis":
            key = rid + "." + str(run["channels"].index(channel))
        lib.db.execute(
            "INSERT OR IGNORE INTO offline_feedback VALUES(?,?,?,?,?,?)",
            (key, pid, rid, channel, time.time(), json.dumps(body, allow_nan=False)),
        )
        return {"id": key}

    @app.api_route(prefix + "/optimization", methods=["GET", "POST"])
    async def optimize(pid: str, rid: str, channel: str, request: Request, goal: str = "balanced"):
        run = selected(pid, rid, channel)
        url = os.getenv("FEEDBACK_URL", "").rstrip("/")
        if not url or not os.getenv("FEEDBACK_HISTORY_KEY"):
            raise HTTPException(503, "反馈服务未启用，仍可人工调参")
        if not run.get("config_id") or goal not in ("balanced", "miss", "false"):
            raise HTTPException(422, "配置或目标不适用")
        if request.method == "POST" and request.headers.get("x-feedback-action") != "deepseek":
            raise HTTPException(403, "请手动发起优化")
        query = urlencode(dict(project=pid, run=rid, channel=channel, goal=goal))
        return await asyncio.to_thread(
            fetch, url, "/api/feedback/offline?" + query, "application/json", request.method
        )
