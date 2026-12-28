"""Project lifecycle, isolation and runtime ownership."""

import asyncio
from contextlib import asynccontextmanager, closing
import json
import logging
import re
import shutil
import sqlite3
import time
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from backend.app import create_app
from backend.configs.store import last_selected
from backend.detectors.models import DetectorConfig
from backend.detectors.registry import Registry
from backend.evaluation.worker import Experiments
from backend.offline.catalog import Library, SCHEME


LOGGER = logging.getLogger(__name__)
PROJECT_ID = re.compile(r"[0-9a-f]{32}")
LOCAL = DetectorConfig(adapter="local", algorithm="startup-mad")
SMED = DetectorConfig(adapter="agent", algorithm="smed")


class ProjectEdit(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    detector: DetectorConfig | None = None
    mode: Literal["online", "offline"] | None = None
    evaluator: Literal["standard"] | None = None
    dataset_version_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")


class Workspaces:
    def __init__(self, legacy, *, agent=None, **options):
        self.legacy, self.agent, self.options = legacy, agent, options
        self.registry = Registry(agent)
        self.root = legacy.directory
        self.library = Library(self.root)
        self.lock = asyncio.Lock()
        self.opened = {}
        self.deleting = set()
        self.in_flight = {}

    @asynccontextmanager
    async def lifespan(self, _app):
        self.root.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.root / "projects.sqlite3", isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("CREATE TABLE IF NOT EXISTS projects (id TEXT PRIMARY KEY, name TEXT NOT NULL, "
                        "detector TEXT NOT NULL, created REAL NOT NULL)")
        self.db.execute("INSERT OR IGNORE INTO projects VALUES (?, ?, ?, ?)",
                        ("legacy", "历史实验", (SMED if self.agent else LOCAL).model_dump_json(), time.time()))
        # Keep the original database and result URLs in place. Only their workspace alias is new.
        try:
            self.registry.initialize(self.db)
            self.library.open(self.db)
            for trash in (self.root / "projects").glob(".deleted-*"):
                project_id = trash.name.removeprefix(".deleted-")
                if not PROJECT_ID.fullmatch(project_id):
                    continue
                try:
                    if self.db.execute("SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone():
                        if not self.store_path(project_id).exists():
                            trash.rename(self.store_path(project_id))
                    else:
                        await asyncio.to_thread(shutil.rmtree, trash)
                except OSError:
                    LOGGER.exception("Could not reconcile deleted project directory %s", trash)
            await self.runtime("legacy")
            yield
        finally:
            try:
                await self.library.shutdown()
                for _, context in reversed(list(self.opened.values())):
                    await context.__aexit__(None, None, None)
            finally:
                self.opened.clear()
                self.db.close()

    def row(self, project_id):
        if project_id in self.deleting or (project_id != "legacy" and not PROJECT_ID.fullmatch(project_id)):
            raise HTTPException(404, "实验不存在")
        row = self.db.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "实验不存在")
        return row

    def store_path(self, project_id):
        return self.root if project_id == "legacy" else self.root / "projects" / project_id

    def detector(self, project_id):
        return DetectorConfig.model_validate_json(self.row(project_id)["detector"])

    def reserve(self, owner):
        for project_id, (app, _) in self.opened.items():
            if project_id != owner and app.state.running():
                raise HTTPException(409, f"实验「{self.row(project_id)['name']}」正在运行，请先结束该实验")

    async def runtime(self, project_id):
        async with self.lock:
            self.row(project_id)
            if project_id not in self.opened:
                directory = self.store_path(project_id)
                if project_id != "legacy" and not directory.is_dir():
                    raise HTTPException(404, "实验数据目录不存在")
                store = self.legacy if project_id == "legacy" else Experiments(
                    directory, self.legacy.esa_url, local_detector=True, report_seconds=self.legacy.report_seconds,
                    esa_view_url=f"{self.legacy.esa_view_url}/projects/{project_id}")
                app = create_app(recordings=directory / "recordings",
                                 experiments=store, offline=bool(self.library.binding(project_id)), agent=self.agent, project_id=project_id,
                                 catalog_busy=lambda: any(a.state.running() for a, _ in self.opened.values()),
                                 resolve_system=lambda d: self.registry.resolve_system(d, project_id),
                                 resolve_algorithm=self.registry.legacy.resolve, resolve_plan=self.registry.legacy.resolve_plan,
                                 detector_config=lambda: self.detector(project_id), reserve=lambda: self.reserve(project_id),
                                 **self.options)
                context = app.router.lifespan_context(app)
                await context.__aenter__()
                self.opened[project_id] = app, context
            return self.opened[project_id][0]

    def describe(self, row):
        project_id = row["id"]
        active = project_id in self.opened and self.opened[project_id][0].state.running()
        binding = self.library.binding(project_id)
        if binding:
            last = self.db.execute("SELECT state,payload FROM offline_runs WHERE project=? ORDER BY created DESC LIMIT 1",
                                   (project_id,)).fetchone()
            return dict(id=project_id, name=row["name"], detector=json.loads(row["detector"]),
                        mode="offline", latest_deployment={k:v for k,v in json.loads(last[1]).items()
                            if k in ("device_name","algorithm_name","device","detector")} if last else None,
                        evaluator=self.library.scheme(project_id), dataset=binding, active=project_id in self.library.jobs,
                        last_evaluation_s=None, last_phase=last[0] if last else None, deletable=True)
        latest, trial = None, None
        db_path = self.store_path(project_id) / "telemetry.sqlite3"
        if db_path.is_file():
            with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as db:
                tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if "reports" in tables:
                    latest = db.execute("SELECT MAX(submitted) FROM reports WHERE status='completed'").fetchone()[0]
                if "trials" in tables:
                    trial = db.execute("SELECT json_extract(payload, '$.phase') FROM trials ORDER BY created DESC LIMIT 1").fetchone()
        return dict(id=project_id, name=row["name"], detector=json.loads(row["detector"]),
                    active=active, last_evaluation_s=latest, last_phase=trial[0] if trial else None,
                    deletable=project_id != "legacy")

    def validate_detector(self, edit):
        if edit.detector and edit.detector.adapter == "system":
            self.registry.deployment(edit.detector)
            if edit.detector.config_id:
                raise HTTPException(422, "请在实验内选择配置版本")
        elif edit.detector and edit.detector.adapter != "local":
            resolve = self.registry.legacy.resolve_plan if edit.detector.adapter == "scheme" else self.registry.legacy.resolve
            client, _ = resolve(edit.detector.algorithm)
            if client is None:
                raise HTTPException(422, "算法对应的检测服务尚未配置")

    async def delete(self, project_id):
        async with self.lock:
            self.row(project_id)
            if project_id == "legacy":
                raise HTTPException(409, "历史实验保留旧接口，可以在评估器清理其记录")
            runtime = self.opened.get(project_id)
            if project_id in self.library.jobs or (runtime and runtime[0].state.busy()):
                raise HTTPException(409, "实验仍在运行或评估，请等待结束后删除")
            if self.in_flight.get(project_id):
                raise HTTPException(409, "实验仍在处理请求，请稍后删除")
            self.deleting.add(project_id)
            folder = self.store_path(project_id)
            trash = folder.with_name(f".deleted-{project_id}")
            try:
                if runtime:
                    self.opened.pop(project_id)
                    await runtime[1].__aexit__(None, None, None)
                if folder.exists():
                    folder.rename(trash)
                try:
                    with self.db:
                        self.db.execute("BEGIN")
                        self.library.forget(project_id)
                        self.db.execute("DELETE FROM projects WHERE id=?", (project_id,))
                except sqlite3.Error:
                    if trash.exists():
                        trash.rename(folder)
                    raise
            except (OSError, sqlite3.Error) as exc:
                raise HTTPException(503, f"无法删除实验数据：{exc}") from exc
            finally:
                self.deleting.discard(project_id)
        if trash.exists():
            try:
                await asyncio.to_thread(shutil.rmtree, trash)
            except OSError:
                LOGGER.exception("Could not remove deleted project's directory %s", trash)

    def list_projects(self):
        rows = self.db.execute("SELECT * FROM projects ORDER BY created DESC").fetchall()
        return {"projects": [self.describe(row) for row in rows if row["id"] not in self.deleting],
                "agent_available": any(client is not None for client in self.registry.targets.values())}

    def add_project(self, edit):
        self.validate_detector(edit)
        if (edit.mode == "offline") != bool(edit.dataset_version_id):
            raise HTTPException(422, "仅离线实验需要且必须选择一个数据集版本")
        if edit.dataset_version_id:
            self.library.info(edit.dataset_version_id)
        project_id = uuid4().hex
        config = edit.detector or (LOCAL if edit.dataset_version_id else None) or (SMED if self.registry.legacy.resolve("smed")[0] is not None else LOCAL)
        folder = self.store_path(project_id)
        (folder / "results").mkdir(parents=True)
        with self.db:
            self.db.execute("BEGIN")
            self.db.execute("INSERT INTO projects VALUES (?, ?, ?, ?)", (project_id, edit.name, config.model_dump_json(), time.time()))
            if edit.dataset_version_id:
                self.db.execute("INSERT INTO offline_settings(project,evaluator) VALUES (?,?)",(project_id,json.dumps(SCHEME)))
                self.db.execute("INSERT INTO offline_bindings VALUES (?,?)", (project_id, edit.dataset_version_id))
        return self.describe(self.row(project_id))

    def get_project(self, project_id):
        return self.describe(self.row(project_id))

    def edit_project(self, project_id, edit):
        current = self.detector(project_id)
        binding = self.library.binding(project_id)
        if (edit.mode is not None and edit.mode != ("offline" if binding else "online")) or (
                "dataset_version_id" in edit.model_fields_set and edit.dataset_version_id != (binding or {}).get("id")):
            raise HTTPException(409, "实验模式与数据集版本创建后不可更换")
        if project_id in self.library.jobs:
            raise HTTPException(409, "检测任务运行中")
        chosen = edit.detector or current
        if chosen != current:
            self.validate_detector(edit)
            if chosen.adapter == "system":
                selected = last_selected(self.db, project_id, chosen.system_id)
                if selected:
                    chosen = chosen.model_copy(update={"config_id": selected})
        detector = chosen.model_dump_json()
        self.db.execute("UPDATE projects SET name=?, detector=? WHERE id=?", (edit.name, detector, project_id))
        return self.describe(self.row(project_id))
