"""Version input, comparison and selection for the next trial."""

import difflib
import hashlib
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from backend.configs import store
from backend.configs.device import MAX_CONFIG_BYTES, read_snapshot
from backend.detectors.models import Key
from backend.detectors.websocket import StreamTarget


class Archive(BaseModel):
    system_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    model_config = ConfigDict(extra="forbid")
    version: Key
    source: Literal["initial", "manual", "external"] = "manual"
    note: str = Field(default="", max_length=240)
    format: Literal["json", "yaml", "toml"]
    content: str = Field(min_length=1, max_length=MAX_CONFIG_BYTES)


class ConfigVersions:
    def __init__(self, catalog):
        self.catalog = catalog
        self.registry = catalog.registry

    def current(self, project, expected=None):
        d = self.catalog.detector(project)
        if d.adapter != "system" or (expected and d.system_id != expected):
            raise HTTPException(409, "实验算法已变更，请刷新页面")
        return d

    def versions(self, project: str):
        d = self.catalog.detector(project)
        if d.adapter != "system":
            return dict(system=None, versions=[], active=None)
        system = self.registry.deployment(d)
        system["can_read"] = not self.catalog.library.binding(project) and isinstance(self.registry.targets.get(system["endpoint"]), StreamTarget)
        system["device"] = self.registry.device_info(system["endpoint"])["name"]
        latest = store.latest_reports(self.catalog, project)
        rows = store.summaries(self.registry.db, project, d.system_id)
        return dict(system=system, active=d.config_id,
                    versions=[dict(row, report=latest.get(row["id"])) for row in rows])

    def archive(self, project: str, item: Archive):
        d = self.current(project, item.system_id)
        db = self.registry.db
        if not item.content.strip() or "\x00" in item.content or len(item.content.encode()) > MAX_CONFIG_BYTES:
            raise HTTPException(422, "请上传非空 UTF-8 文本，最大 256 KiB")
        digest = hashlib.sha256(item.content.encode()).hexdigest()
        return store.insert(db, project, d, item, digest)

    async def read_device(self, project: str, system_id: str):
        if self.catalog.library.binding(project):
            raise HTTPException(409,"离线实验请使用自动初始化或导入配置")
        system = self.registry.deployment(self.current(project, system_id))
        target = self.registry.targets.get(system["endpoint"])
        content, digest = await read_snapshot(target, system)
        self.current(project, system_id)
        rows = store.summaries(self.registry.db, project, system_id)
        for row in rows:
            if row["sha256"] == digest:
                return dict(version=row["version"], created=False)
        used = {r["version"] for r in rows}
        n = len(rows) + 1
        while f"V{n}" in used:
            n += 1
        item = Archive(system_id=system_id, version=f"V{n}", source="external" if rows else "initial",
                       note="读取自设备 " + system["endpoint"], format="json", content=content)
        self.archive(project, item)
        return dict(version=item.version, created=True)

    def detail(self, project: str, key: str, compare: str | None = None):
        d = self.current(project)
        item = store.config(self.registry.db, project, d.system_id, key)
        if compare:
            other = store.config(self.registry.db, project, d.system_id, compare)
            item["diff"] = list(difflib.unified_diff(other["content"].splitlines(), item["content"].splitlines(),
                                                     other["version"], item["version"], lineterm=""))
        return item

    def activate(self, project: str, key: str):
        d = self.current(project)
        store.activate(self.registry.db, project, d, key)
        return dict(active=key)
