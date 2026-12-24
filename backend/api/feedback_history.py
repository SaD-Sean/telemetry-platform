"""Append-only feedback snapshots in the current experiment's database."""
import hashlib
import json
import os
import secrets
import time

from pydantic import BaseModel, ConfigDict, Field
from fastapi import HTTPException, Query, Request

ROOT = "/api/feedback/history"
FIELDS = "id, kind, config_id, version, detector, run_id, evaluation_id, saved, restored"


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    min_seconds: float | None = Field(default=None, gt=0, le=31536000)
    min_normal: float = Field(default=0, ge=0, le=31536000)
    min_events: int = Field(default=1, ge=1, le=1000000)
    excluded: list[str] = Field(default_factory=list, max_length=10000)
    revision: int = Field(default=0, ge=0)


def register(app, project_id, require_store):
    @app.get("/api/feedback/policy")
    async def policy():
        row = require_store().db.execute("SELECT payload FROM feedback_policy WHERE id=1").fetchone()
        return Policy.model_validate_json(row[0]) if row else Policy()

    @app.post("/api/feedback/policy")
    async def update_policy(request: Request, body: Policy):
        if request.headers.get("x-feedback-action") != "policy":
            raise HTTPException(403, "请从反馈工作台保存")
        current = await policy()
        if current.revision != body.revision:
            raise HTTPException(409, "筛选条件已更改，请刷新")
        store = require_store()
        for rid in set(body.excluded) - set(current.excluded):
            store.queries.lookup(rid)
        body.excluded = sorted(set(body.excluded))
        body.revision += 1
        store.db.execute("INSERT OR REPLACE INTO feedback_policy VALUES (1,?)", (body.model_dump_json(),))
        return body

    @app.get(ROOT)
    async def history(config_id: str | None = None, kind: str | None = None,
                      before: int | None = None, limit: int = Query(25, ge=1, le=100)):
        db = require_store().db
        rows = db.execute(f"""SELECT rowid AS cursor,{FIELDS} FROM feedback_history
            WHERE (? IS NULL OR config_id=?) AND (? IS NULL OR kind=?)
            AND (? IS NULL OR rowid<?) ORDER BY rowid DESC LIMIT ?""",
            (config_id, config_id, kind, kind, before, before, limit + 1)).fetchall()
        versions = db.execute("SELECT DISTINCT config_id,version FROM feedback_history ORDER BY version")
        return dict(items=list(map(dict, rows[:limit])), versions=list(map(dict, versions)),
                    next_cursor=rows[limit-1]["cursor"] if len(rows) > limit else None)

    @app.get(ROOT + "/{record_id}")
    async def detail(record_id: str):
        row = require_store().db.execute(
            f"SELECT {FIELDS},payload FROM feedback_history WHERE id=?", (record_id,)).fetchone()
        if not row:
            raise HTTPException(404, "当前实验没有此反馈记录")
        return dict(dict(row), payload=json.loads(row["payload"]))

    @app.post(ROOT)
    async def archive(request: Request):
        key = os.getenv("FEEDBACK_HISTORY_KEY")
        if not key or not secrets.compare_digest(request.headers.get("x-feedback-key", "").encode(), key.encode()):
            raise HTTPException(403, "仅反馈服务可以归档")
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 4194304:
                raise HTTPException(413, "反馈记录过大")
        try:
            data = json.loads(body)
            return save(require_store(), project_id or "legacy", data)
        except (KeyError, TypeError, ValueError, AttributeError, RecursionError) as exc:
            raise HTTPException(422, "反馈记录格式错误") from exc


def save(store, project, data):
    db = store.db
    kind, payload = data["kind"], data["payload"]
    required = {"quality": "quality", "diagnosis": "diagnosis", "analysis": "analysis", "optimization": "result", "deepseek": "job"}
    if not isinstance(payload, dict) or required[kind] not in payload:
        raise ValueError
    if kind == "deepseek" and payload["job"]["status"] != "done":
        raise ValueError
    run, eid = data["run"], data["evaluation"]
    if data["project"] != project or not isinstance(run, str) or not isinstance(eid, str):
        raise HTTPException(409, "实验标识不匹配")
    _, trial = store.queries.lookup(run)
    cfg = (trial.get("registration") or {}).get("configuration") or {}
    cid = (trial.get("detector") or {}).get("config_id") or ""
    detector = trial.get("detector_version") or "startup-mad/v1"
    version = str(cfg.get("version") or ("默认配置" if not cid else cid[:8]))
    report = db.execute("SELECT session_id FROM reports WHERE id=? AND status='completed'", (eid,)).fetchone()
    if (not report or report[0] not in trial["session_ids"].values()
            or trial.get("evaluation_id") not in (eid, None)
            or (data["config"] or "") != cid or data["detector"] != detector
            or (cfg.get("id") and cfg["id"] != cid)
            or (data.get("version") and str(data["version"]) != version)):
        raise HTTPException(409, "评估、检测器或配置版本与轮次不匹配")
    encoded = json.dumps(payload, sort_keys=True, allow_nan=False, ensure_ascii=False)
    identity = json.dumps([project, run, eid, cid, kind, encoded], ensure_ascii=False)
    record = hashlib.sha256(identity.encode()).hexdigest()
    result = db.execute(f"""INSERT INTO feedback_history ({FIELDS},payload)
        VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING""",
        (record, kind, cid, version, detector, run, eid, time.time(), int(data.get("restored") is True), encoded))
    return dict(id=record, created=bool(result.rowcount))
