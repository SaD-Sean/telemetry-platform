"""Legacy catalog for agent and scheme adapters only."""
import asyncio
import json
import time
from uuid import uuid4

from fastapi import HTTPException
from websockets.exceptions import WebSocketException

from backend.detectors.legacy import plans
from backend.detectors.legacy.plans import Algorithm


class LegacyCatalog:
    def __init__(self, registry):
        self.registry = registry

    def initialize(self, db):
        self.db = db
        plans.initialize(db)
        db.execute("""CREATE TABLE IF NOT EXISTS algorithms (
            algorithm TEXT PRIMARY KEY, name TEXT NOT NULL, version TEXT NOT NULL, endpoint TEXT NOT NULL)""")
        db.execute("INSERT OR IGNORE INTO algorithms VALUES ('smed', 'SMED', '', 'default')")
        # Previous releases allowed a free-form ID on each remote project.
        db.execute("""INSERT OR IGNORE INTO algorithms
            SELECT json_extract(detector,'$.algorithm'), json_extract(detector,'$.algorithm'), '', 'default'
            FROM projects WHERE json_extract(detector,'$.adapter')='agent'""")

    def lookup(self, key):
        row = self.db.execute("SELECT * FROM algorithms WHERE algorithm=?", (key,)).fetchone()
        if row is None:
            raise HTTPException(404, "算法未注册")
        details = self.db.execute("SELECT payload FROM algorithm_details WHERE algorithm=?", (key,)).fetchone()
        return Algorithm(**dict(row), **(json.loads(details[0]) if details else {})).model_dump()

    def save(self, item):
        base = {"algorithm", "name", "version", "endpoint"}
        self.db.execute("""INSERT INTO algorithms VALUES (:algorithm,:name,:version,:endpoint)
            ON CONFLICT(algorithm) DO UPDATE SET name=excluded.name,version=excluded.version,
            endpoint=excluded.endpoint""", item.model_dump(include=base))
        self.db.execute("INSERT OR REPLACE INTO algorithm_details VALUES (?,?)",
                        (item.algorithm, item.model_dump_json(exclude=base)))

    def resolve_plan(self, key):
        plan = plans.plan_by_id(self.db, key)
        client = self.registry.targets.get(plan["endpoint"])
        return client if plans.available(self.registry, plan) else None, dict(scheme=plan, endpoint=plan["endpoint"])

    def resolve(self, key):
        item = self.lookup(key)
        client = self.registry.targets.get(item["endpoint"])
        return client if plans.supported(self.registry, item["endpoint"], item) else None, item

    def usage(self, key):
        return self.db.execute("""SELECT count(*) FROM projects WHERE json_extract(detector,'$.adapter')='agent'
            AND json_extract(detector,'$.algorithm')=?""", (key,)).fetchone()[0]

    def validate(self, item):
        if item.algorithm == "startup-mad":
            raise HTTPException(409, "该 ID 已由本地验证检测器使用")
        keys = [item.endpoint, *item.additional]
        if len(set(keys)) != len(keys) or any(k not in self.registry.targets for k in keys):
            raise HTTPException(422, "请选择平台已配置的检测服务")

    def algorithms(self):
        endpoints = []
        for key, client in self.registry.targets.items():
            url = getattr(client or self.registry.manual.get(key), "url", "")
            endpoints.append(dict(**self.registry.device_info(key), key=key, url=url,
                                  configured=client is not None, transport="websocket"))
        rows = self.db.execute("""SELECT a.*, COALESCE(p.total, 0) AS projects
            FROM algorithms a LEFT JOIN (
                SELECT json_extract(detector,'$.algorithm') AS algorithm, count(*) AS total
                FROM projects WHERE json_extract(detector,'$.adapter')='agent' GROUP BY algorithm
            ) p ON a.algorithm=p.algorithm ORDER BY a.algorithm COLLATE NOCASE""")
        items = []
        for row in rows.fetchall():
            item = self.lookup(row["algorithm"])
            items.append(dict(item, projects=row["projects"], available=self.resolve(row["algorithm"])[0] is not None))
        return {"algorithms": items, "endpoints": endpoints}

    def add(self, item):
        self.validate(item)
        if self.db.execute("SELECT 1 FROM algorithms WHERE algorithm=?", (item.algorithm,)).fetchone():
            raise HTTPException(409, "该算法 ID 已注册")
        self.save(item)
        return item

    def edit(self, key, item):
        self.lookup(key)
        if item.algorithm != key:
            raise HTTPException(422, "算法 ID 不可修改")
        self.validate(item)
        self.save(item)
        return item

    def remove(self, key):
        self.lookup(key)
        if key == "smed" or self.usage(key):
            raise HTTPException(409, "默认算法或实验正在引用的算法不能删除")
        if self.db.execute("""SELECT 1 FROM detector_plans, json_each(payload,'$.algorithms') a
                                  WHERE a.key=? LIMIT 1""", (key,)).fetchone():
            raise HTTPException(409, "检测方案已引用此算法")
        self.db.execute("DELETE FROM algorithm_details WHERE algorithm=?", (key,))
        self.db.execute("DELETE FROM algorithms WHERE algorithm=?", (key,))

    def device(self, item):
        if item.endpoint not in self.registry.targets:
            raise HTTPException(422, "请选择已配置的可信地址")
        self.db.execute("""INSERT INTO detector_devices(endpoint,name) VALUES (?,?)
            ON CONFLICT(endpoint) DO UPDATE SET name=excluded.name""", (item.endpoint, item.name))
        return item

    async def sync(self, endpoint):
        client = self.registry.targets.get(endpoint)
        if not client:
            raise HTTPException(422, "设备未配置连接地址")
        try:
            async with asyncio.timeout(10):
                caps = await plans.discover(client)
        except (ValueError, OSError, RuntimeError, WebSocketException) as exc:
            raise HTTPException(502, "无法同步，请检查连接和设备能力接口。已有配置未改变。") from exc
        db = self.db
        conflicts = []
        db.execute("BEGIN IMMEDIATE")
        try:
            for d in caps.algorithms:
                if db.execute("SELECT 1 FROM algorithms WHERE algorithm=?", (d.algorithm,)).fetchone():
                    old = self.lookup(d.algorithm)
                    if old["version"] and d.version != old["version"]:
                        conflicts.append(d.algorithm)
                        continue
                    if old["parameters"] and old["parameters"] != d.model_dump()["parameters"]:
                        conflicts.append(d.algorithm)
                        continue
                    if endpoint not in [old["endpoint"], *old["additional"]]:
                        old["additional"].append(endpoint)
                    item = Algorithm(**{**d.model_dump(), "name": old["name"], "endpoint": old["endpoint"],
                                        "additional": old["additional"]})
                else:
                    item = Algorithm(**d.model_dump(), endpoint=endpoint)
                self.save(item)
            db.execute("""INSERT INTO detector_devices(endpoint,synced,capabilities) VALUES (?,?,?)
                 ON CONFLICT(endpoint) DO UPDATE SET synced=excluded.synced, capabilities=excluded.capabilities""",
                       (endpoint, time.time(), caps.model_dump_json()))
            db.commit()
        except Exception:
            db.rollback()
            raise
        return dict(count=len(caps.algorithms), conflicts=conflicts)

    def schemes(self):
        rows = self.db.execute("SELECT payload FROM detector_plans ORDER BY rowid DESC")
        items = [json.loads(row[0]) for row in rows]
        return dict(schemes=[dict(p, available=plans.available(self.registry, p)) for p in items], channels=plans.catalog_channels())

    def create(self, item):
        db = self.db
        plan = plans.build(self.registry, item)
        latest = db.execute("SELECT id,version FROM detector_plans WHERE name=? ORDER BY version DESC LIMIT 1",
                            (item.name,)).fetchone()
        if item.parent:
            plans.plan_by_id(db, item.parent)
        if latest and latest["id"] != item.parent:
            raise HTTPException(409, "同名方案已存在，请基于最新版本修改或更换名称")
        version = latest["version"] + 1 if latest else 1
        key = f"plan-{uuid4().hex[:16]}-v{version}"
        plan.update(id=key, version=version)
        db.execute("INSERT INTO detector_plans VALUES (?,?,?,?)",
                   (key, item.name, version, json.dumps(plan, ensure_ascii=False, allow_nan=False)))
        return plan
