"""Dataset catalog and project-scoped offline queries."""

import asyncio
import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import Field

from backend.api import offline_versions, offline_feedback
from backend.configs.versions import Archive, ConfigVersions
from backend.core import STATIC
from backend.detectors.websocket import StreamTarget
from backend.offline import dataset, official
from backend.offline.protocol import document, offline_url
from backend.offline.remote import RemoteJob, ranges
from backend.offline.runner import Window, estimate, series


class RunWindow(Window):
    system_id: str | None = Field(default=None,pattern=r"^(local|[a-f0-9]{32})$")
    source_run: str | None = None
    config_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")

    def window(self):
        return Window(**self.model_dump(exclude={"config_id","system_id","source_run"}))


class Calibration(Window):
    sample_limit: int = Field(default=10000, ge=1, le=100000, strict=True)
    system_id: str = Field(pattern=r"^[a-f0-9]{32}$")


def register(app, catalog):
    versions = ConfigVersions(catalog)
    lib = catalog.library

    @app.get("/datasets", include_in_schema=False)
    def page():
        return HTMLResponse((STATIC / "datasets" / "index.html").read_text("utf-8"))

    @app.get("/api/datasets")
    async def listing():
        rows = lib.db.execute("""SELECT info, (SELECT COUNT(*) FROM offline_bindings b WHERE b.dataset=v.id)
                                FROM dataset_versions v ORDER BY name,version DESC""")
        return {"datasets": [dict(**json.loads(r[0]), references=r[1]) for r in rows]}

    @app.get("/api/datasets/inbox")
    async def inbox():
        if (
            lib.inbox == lib.root.resolve()
            or lib.inbox in lib.root.resolve().parents
            or lib.root.resolve() in lib.inbox.parents
        ):
            raise HTTPException(409, "请将暂存区与平台数据目录分开")
        lib.inbox.mkdir(parents=True, exist_ok=True)
        return {
            "directories": sorted(
                p.name
                for p in lib.inbox.iterdir()
                if p.is_dir() and not p.is_symlink() and not p.name.startswith(".")
            )
        }

    @app.post("/api/datasets", status_code=201)
    async def ingest(request: Request, directory: str | None = None):
        if request.headers.get("x-dataset-action") != "import":
            raise HTTPException(403, "缺少导入标识")
        if lib.import_lock.locked():
            raise HTTPException(409, "正在导入其他数据集，请稍后重试")
        async with lib.import_lock:
            lib.root.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=lib.root) as tmp:
                dest = Path(tmp) / "snapshot"
                dest.mkdir()
                try:
                    if directory is not None:
                        if directory not in (await inbox())["directories"]:
                            raise HTTPException(404, "请选择暂存区中的数据集")
                        await asyncio.to_thread(dataset.snapshot, lib.inbox / directory, dest)
                    else:
                        archive = Path(tmp) / "source.zip"
                        with archive.open("wb") as stream:
                            async for part in request.stream():
                                if stream.tell() + len(part) > 4 * 1024**3:
                                    raise HTTPException(413, "上传超过 4 GiB，请使用服务器目录导入")
                                await asyncio.to_thread(stream.write, part)
                        await asyncio.to_thread(dataset.unpack, archive, dest)
                    info, index = await asyncio.to_thread(dataset.validate, dest)
                    return lib.publish(dest, info, index)
                except (
                    ValueError,
                    TypeError,
                    KeyError,
                    OSError,
                    BadZipFile,
                    RuntimeError,
                    OverflowError,
                    EOFError,
                ) as exc:
                    detail = "缺少必需文件" if isinstance(exc, FileNotFoundError) else str(exc)[:360]
                    raise HTTPException(422, "数据集校验失败 · " + detail) from exc

    @app.delete("/api/datasets/{key}")
    async def remove(key: str):
        await asyncio.to_thread(shutil.rmtree, lib.delete(key))
        return {"deleted": True}

    prefix = "/projects/{pid}/api/offline"

    def bound(pid):
        catalog.row(pid)
        info = lib.binding(pid)
        if not info:
            raise HTTPException(409, "仅离线实验可用")
        return info, lib.root / info["id"]

    async def load(pid, window=None):
        info, folder = bound(pid)
        index = await asyncio.to_thread(lambda: json.loads((folder / "index.json").read_text("utf-8")))
        bound(pid)
        if window:
            try:
                window.validate_range(info, index)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
        return info, folder, index

    offline_versions.register(app,catalog,load)
    offline_feedback.register(app,catalog,load)

    @app.get(prefix)
    async def details(pid: str):
        info, _, index = await load(pid)
        return dict(dataset=info, adapter=catalog.detector(pid).adapter, **index)

    def target(pid, expected=None):
        system = catalog.registry.deployment(versions.current(pid, expected))
        endpoint = catalog.registry.targets.get(system["endpoint"])
        if not isinstance(endpoint, StreamTarget):
            raise HTTPException(409, "请先启用已注册设备的 WebSocket 地址")
        try:
            offline_url(endpoint.url)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        return endpoint, system

    def selected(pid, request):
        key = request.config_id or (None if request.system_id else catalog.detector(pid).config_id)
        if not key:
            raise HTTPException(409, "请先获取默认配置或选择历史版本")
        row = offline_versions.detail(catalog.db,pid,key)
        if row["system_id"] != (request.system_id or catalog.detector(pid).system_id):
            raise HTTPException(409,"配置不属于本轮设备和算法")
        cfg = {k:row[k] for k in ("id","version","format","content","sha256")}
        cfg["legacy"] = row["source"]=="initial" and row["parameters"]==[]
        try:
            doc=document(cfg)
            limits = ranges(request.window(),doc if cfg["legacy"] else {})
        except (KeyError, ValueError, TypeError, AttributeError) as exc:
            raise HTTPException(422, "请检查所选配置及时间范围 · " + str(exc)) from exc
        return key, cfg, limits

    @app.post(prefix + "/estimate")
    async def preview(pid: str, window: RunWindow):
        _, folder, index = await load(pid, window)
        limits = selected(pid, window)[2] if window.config_id else None
        return await asyncio.to_thread(estimate, folder, window.window(), index, limits)

    @app.post(prefix + "/initialize", status_code=202)
    async def initialize(pid: str, request: Calibration):
        info, folder, index = await load(pid, request)
        endpoint, system = target(pid, request.system_id)
        used = {v["version"] for v in versions.versions(pid)["versions"]}
        n = 1
        while f"V{n}" in used:
            n += 1
        version = f"V{n}"
        window = Window(channels=request.channels, start_ns=request.start_ns, end_ns=request.end_ns)
        job = RemoteJob(endpoint, system, index, version=version, limit=request.sample_limit)
        metadata = {
            "system_id": system["id"],
            "dataset_version_id": info["id"],
            "config_version": version,
            "sample_limit": request.sample_limit,
        }

        def archive(cfg):
            count = sum(r["status"] == "ready" for r in job.progress["reports"].values())
            item = Archive(
                system_id=system["id"],
                version=version,
                source="initial",
                format="json",
                content=cfg["content"],
                note=f"设备自动初始化 · {count}/{len(request.channels)} 个通道 · 每通道最多 {request.sample_limit} 个有效点",
            )
            return versions.archive(pid, item)["id"]

        return lib.start(
            pid,
            folder,
            catalog.store_path(pid) / "offline",
            window,
            job=job,
            metadata=metadata,
            archive=archive,
        )

    @app.post(prefix + "/wave")
    async def wave(pid: str, window: Window, run_id: str | None = None):
        _, folder, _ = await load(pid, window)
        if len(window.channels) != 1:
            raise HTTPException(422, "一次读取一个通道")
        name = window.channels[0]
        out = await asyncio.to_thread(series, folder / "channels" / (name + ".parquet"), window)
        if run_id:
            run = next(
                (
                    r
                    for r in lib.history(pid)
                    if r["id"] == run_id and r["state"] == "completed" and name in r["channels"]
                ),
                None,
            )
            if not run:
                raise HTTPException(404, "本轮没有该通道的结果")
            path = catalog.store_path(pid) / "offline" / run_id / (name + ".parquet")
            out["scores"] = await asyncio.to_thread(series, path, window)
            out["threshold"] = run.get("thresholds",{}).get(name,{}).get("threshold")
        return out

    @app.get(prefix + "/runs")
    async def runs(pid: str):
        bound(pid)
        detector = catalog.detector(pid)
        init = lib.initialization(pid, detector.system_id) if detector.adapter == "system" else None
        return {"runs": lib.history(pid), "initialization": init}

    review_slots = asyncio.Semaphore(2)

    async def analyze(pid: str, rid: str, retry=False):
        async with review_slots:
            info, _, index = await load(pid)
            run = next((r for r in lib.history(pid) if r["id"] == rid), None)
            if not run or run["state"] != "completed":
                raise HTTPException(404, "本实验没有该已完成轮次")
            folder = catalog.store_path(pid) / "offline" / run["id"]
            return await official.assess(lib,pid,folder,run,index,info.get("labels_complete"),retry)

    @app.get(prefix + "/runs/{rid}/review")
    async def diagnostics(pid: str, rid: str):
        return await analyze(pid, rid)

    @app.post(prefix + "/runs/{rid}/evaluate")
    async def retry_evaluation(pid: str, rid: str):
        return await analyze(pid,rid,retry=True)

    @app.get(prefix + "/runs/{rid}/compare/{other}")
    async def comparison(pid: str, rid: str, other: str):
        info, _, index = await load(pid)
        reports = [await analyze(pid,r) for r in (rid,other)]
        lookup = {r["id"]:r for r in lib.history(pid)}
        return await asyncio.to_thread(official.compare, catalog.store_path(pid)/"offline",
                                       [lookup[rid],lookup[other]], reports,index,info.get("labels_complete"))

    @app.post(prefix + "/runs", status_code=202)
    async def start(pid: str, window: RunWindow):
        info, folder, index = await load(pid, window)
        output = catalog.store_path(pid) / "offline"
        if window.source_run and not any(r["id"]==window.source_run and r["state"]=="completed" for r in lib.history(pid)):
            raise HTTPException(409,"复验基线不存在")
        sid=window.system_id or catalog.detector(pid).system_id
        if sid=="local" or not sid and catalog.detector(pid).adapter=="local":
            if window.config_id:
                raise HTTPException(409, "本地检测器不接受远端配置")
            return lib.start(pid,folder,output,window.window(),metadata=dict(detector="startup-mad/v1",
                device="local",source_run=window.source_run))
        endpoint, system = offline_versions.target(catalog,sid)
        key, cfg, _ = selected(pid, window)
        metadata = {
            "detector": system["algorithm"] + "/" + system["version"],
            "system_id": system["id"],
            "device": system["endpoint"],
            "device_name": catalog.registry.device_info(system["endpoint"])["name"],
            "algorithm_name": system["name"],
            "source_run": window.source_run,
            "config_id": key,
            "config_version": cfg["version"],
            "config_sha256": cfg["sha256"],
            "dataset_version_id": info["id"],
        }
        return lib.start(
            pid,
            folder,
            output,
            window.window(),
            job=RemoteJob(endpoint, system, index, cfg=cfg),
            metadata=metadata,
        )

    @app.post(prefix + "/runs/{rid}/cancel")
    async def cancel(pid: str, rid: str):
        bound(pid)
        if pid not in lib.jobs or lib.jobs[pid][0].id != rid:
            raise HTTPException(409, "任务已结束")
        lib.jobs[pid][0].stop.set()
        return {"stopping": True}
