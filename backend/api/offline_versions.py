"""Offline snapshots never activate an online deployment or change another run."""

import hashlib
import json
import sqlite3
import time
from threading import Event
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from backend.configs.store import summaries
from backend.detectors.websocket import StreamTarget
from backend.offline.protocol import Client, document, offline_url


class Snapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")
    system_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    channels: list[str] = Field(default_factory=list)
    parent: str | None = None
    content: str | None = Field(default=None, max_length=262144)
    feedback_id: str | None = None
    note: str = Field(default="", max_length=240)


def target(catalog, sid):
    row = catalog.db.execute(
        "SELECT id,algorithm,name,version,endpoint FROM detection_systems WHERE id=?", (sid,)
    ).fetchone()
    if not row:
        raise HTTPException(404, "设备算法不存在")
    endpoint = catalog.registry.targets.get(row["endpoint"])
    if not isinstance(endpoint, StreamTarget):
        raise HTTPException(409, "请先启用设备 WebSocket 服务")
    try:
        offline_url(endpoint.url)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return endpoint, dict(row)


def detail(db, pid, key):
    row = db.execute(
        """SELECT c.*,m.parent,m.parameters,m.origin FROM experiment_configs c
                        LEFT JOIN offline_versions m ON c.id=m.id AND c.project_id=m.project
                        WHERE c.project_id=? AND c.id=?""",
        (pid, key),
    ).fetchone()
    if not row:
        raise HTTPException(404, "找不到本实验的配置")
    return dict(dict(row), parameters=json.loads(row["parameters"] or "[]"))


def register(app, catalog, load):
    prefix = "/projects/{pid}/api/offline/versions"

    @app.post("/api/detection-systems/{sid}/offline-capabilities")
    async def capabilities(sid: str):
        endpoint, system = target(catalog, sid)
        try:
            info = await Client(endpoint, system, Event()).capabilities()
            ops = info["operations"]
            if not isinstance(ops, list) or not isinstance(info.get("data_types"), list):
                raise ValueError("离线能力声明无效")
            return {
                "batch": "start" in ops and "validate_config" in ops,
                "defaults": "get_configuration" in ops,
                "max_channels": int(info["max_channels"]),
                "max_batch": int(info["max_batch"]),
                "data_types": info["data_types"],
                "timing": bool(info.get("timing")),
            }
        except Exception as exc:
            raise HTTPException(502, "未能核实离线能力，请检查设备连接及算法版本") from exc

    @app.get(prefix)
    async def listing(pid: str, system_id: str):
        await load(pid)
        row = catalog.db.execute(
            "SELECT recommended FROM offline_settings WHERE project=?", (pid,)
        ).fetchone()
        return dict(
            versions=[dict(v) for v in summaries(catalog.db, pid, system_id)],
            recommended=row[0] if row else None,
        )

    @app.get(prefix + "/{key}")
    async def show(pid: str, key: str):
        await load(pid)
        return detail(catalog.db, pid, key)

    @app.post(prefix + "/{key}/recommend")
    async def recommend(pid: str, key: str):
        await show(pid, key)
        catalog.db.execute(
            """INSERT INTO offline_settings VALUES(?,?,?)
            ON CONFLICT(project) DO UPDATE SET recommended=excluded.recommended""",
            (pid, json.dumps(catalog.library.scheme(pid)), key),
        )
        return {"recommended": key}

    @app.post(prefix, status_code=201)
    async def save(pid: str, body: Snapshot):
        _, _, index = await load(pid)
        db = catalog.db
        endpoint, system = target(catalog, body.system_id)
        client = Client(endpoint, system, Event())
        meta = {c["channel_id"]: c for c in index["channels"]}
        parent = detail(db, pid, body.parent) if body.parent else None
        source = "manual" if parent else "external"
        if parent and parent["system_id"] != body.system_id:
            source = "migration"
        text = body.content
        if body.feedback_id:
            row = db.execute(
                "SELECT run,payload FROM offline_feedback WHERE id=? AND project=?", (body.feedback_id, pid)
            ).fetchone()
            if not row or not parent or source == "migration":
                raise HTTPException(409, "建议与目标部署不匹配")
            payload = json.loads(row["payload"])
            if payload.get("config_id") != parent["id"] or not payload.get("candidate"):
                raise HTTPException(409, "建议与基线不匹配")
            text = json.dumps(payload["candidate"], ensure_ascii=False, allow_nan=False)
            source = "feedback"
        params = []
        try:
            if source == "migration" and text is not None:
                raise ValueError("迁移需直接校验源配置")
            if text is None and parent:
                text = parent["content"]
            if text is None:
                if (
                    not body.channels
                    or len(set(body.channels)) != len(body.channels)
                    or not set(body.channels) <= meta.keys()
                ):
                    raise ValueError("请选择本数据集的通道")
                request = [
                    {k: meta[n][k] for k in ("channel_id", "data_type", "semantic_type")}
                    for n in body.channels
                ]
                defaults = await client.defaults(request)
                text = defaults["content"]
                params = defaults.get("parameters", [])
                source = "default"
            previous = list(summaries(db, pid, body.system_id))
            versions = {r["version"] for r in previous}
            n = 1
            while f"V{n}" in versions:
                n += 1
            cfg = dict(
                id=uuid4().hex,
                version=f"V{n}",
                format="json",
                content=text,
                sha256=hashlib.sha256(text.encode()).hexdigest(),
            )
            document(cfg)
            validation = await client.validate(cfg)
            params = validation.get("parameters", params)
            if not isinstance(params, list) or not all(
                isinstance(p, dict) and isinstance(p.get("path"), str) for p in params
            ):
                raise ValueError("设备参数描述无效")
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(422, str(exc)[:300]) from exc
        except Exception as exc:
            raise HTTPException(502, "检测服务未能校验配置") from exc
        catalog.row(pid)
        if source == "default":
            same = next((r for r in previous if r["sha256"] == cfg["sha256"]), None)
            if same:
                return detail(db, pid, same["id"])
        try:
            with db:
                db.execute("BEGIN IMMEDIATE")
                db.execute(
                    """INSERT INTO experiment_configs(project_id,id,system_id,version,source,note,format,
                           content,sha256,created) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (
                        pid,
                        cfg["id"],
                        body.system_id,
                        cfg["version"],
                        source,
                        body.note,
                        cfg["format"],
                        text,
                        cfg["sha256"],
                        time.time(),
                    ),
                )
                db.execute(
                    "INSERT INTO offline_versions VALUES(?,?,?,?,?)",
                    (cfg["id"], pid, body.parent, json.dumps(params, allow_nan=False), body.feedback_id),
                )
        except sqlite3.IntegrityError as exc:
            raise HTTPException(409, "版本已更新，请刷新重试") from exc
        return detail(db, pid, cfg["id"])
