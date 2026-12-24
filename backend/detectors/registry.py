"""Trusted WebSocket endpoints and device registration."""

import json
import os
import sqlite3
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from backend.configs import store
from backend.detectors.legacy.catalog import LegacyCatalog
from backend.detectors.models import Key
from backend.detectors.websocket import StreamTarget


def make_target(url):
    return StreamTarget(url)


class Endpoint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str


class Registration(Endpoint):
    endpoint: Key
    name: str = Field(min_length=1, max_length=80)
    url: str = Field(min_length=1, max_length=512)


class System(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    algorithm: Key
    name: str = Field(min_length=1, max_length=80)
    version: str = Field(min_length=1, max_length=64)


class Registry:
    def __init__(self, agent):
        self.targets = {"default": agent}
        extra = TypeAdapter(dict[str, Endpoint]).validate_json(os.getenv("DETECTOR_AGENT_ENDPOINTS", "{}"))
        for key, config in extra.items():
            if not key.strip() or key != key.strip() or len(key) > 64 or key == "default":
                raise ValueError("检测服务名称无效或与 default 重复")
            self.targets[key] = make_target(config.url)
        self.legacy = LegacyCatalog(self)

    def install_device(self, key, config):
        client = make_target(config.url) if config.url in self.allowed_urls and config.url.startswith(("ws://", "wss://")) else None
        self.targets[key] = client
        self.manual[key] = config

    def initialize(self, db):
        self.db = db
        db.execute("""CREATE TABLE IF NOT EXISTS detector_devices (
            endpoint TEXT PRIMARY KEY, name TEXT, synced REAL, capabilities TEXT)""")
        self.legacy.initialize(db)
        self.allowed_urls = set(TypeAdapter(list[str]).validate_json(os.getenv("DETECTOR_ALLOWED_URLS", "[]")))
        self.manual = {}
        db.execute("""CREATE TABLE IF NOT EXISTS detector_addresses(
            endpoint TEXT PRIMARY KEY, url TEXT NOT NULL UNIQUE)""")
        for key, url in db.execute("SELECT endpoint,url FROM detector_addresses"):
            if key in self.targets:
                raise ValueError(f"检测设备 ID {key} 与启动配置重复")
            self.install_device(key, Endpoint(url=url))

        db.executescript("""
            CREATE TABLE IF NOT EXISTS detection_systems(
                id TEXT PRIMARY KEY, algorithm TEXT NOT NULL, name TEXT NOT NULL, version TEXT NOT NULL,
                endpoint TEXT NOT NULL, output TEXT NOT NULL, default_config TEXT,
                UNIQUE(endpoint, algorithm, version));
        """)
        store.initialize(db)

    def device_info(self, endpoint):
        row = self.db.execute("SELECT * FROM detector_devices WHERE endpoint=?", (endpoint,)).fetchone()
        return dict(name=(row and row["name"]) or ("默认检测服务" if endpoint == "default" else endpoint),
                    synced=row and row["synced"], capabilities=json.loads(row["capabilities"])
                    if row and row["capabilities"] else None)

    def register_device(self, item):
        try:
            addr = urlsplit(item.url)
            if (not item.name.strip() or not addr.port or any(ch.isspace() for ch in item.url)
                    or not item.url.startswith(("ws://", "wss://"))):
                raise ValueError
            target = make_target(item.url)
        except ValueError as exc:
            raise HTTPException(422, "请填写有效名称和带端口的 WebSocket 地址") from exc
        urls = {d.url for d in self.manual.values()}
        urls.update(getattr(client, "url", "") for client in self.targets.values())
        if item.endpoint in self.targets or target.url in urls:
            raise HTTPException(409, "设备 ID 或地址已存在")
        config = Endpoint(url=target.url)
        db = self.db
        db.execute("BEGIN IMMEDIATE")
        try:
            # Older databases require a zero in the unused third column.
            legacy = any(col[1] == "udp_port" for col in db.execute("PRAGMA table_info(detector_addresses)"))
            sql = ("INSERT INTO detector_addresses(endpoint,url,udp_port) VALUES (?,?,0)" if legacy
                   else "INSERT INTO detector_addresses(endpoint,url) VALUES (?,?)")
            db.execute(sql, (item.endpoint, config.url))
            db.execute("INSERT INTO detector_devices(endpoint,name) VALUES (?,?)", (item.endpoint, item.name.strip()))
            db.commit()
        except Exception:
            db.rollback()
            raise
        self.install_device(item.endpoint, config)
        return dict(endpoint=item.endpoint, configured=self.targets[item.endpoint] is not None)

    def deployment(self, detector):
        row = self.db.execute("SELECT id,algorithm,name,version,endpoint FROM detection_systems WHERE id=?",
                              (detector.system_id,)).fetchone()
        if not row or row["algorithm"] != detector.algorithm:
            raise HTTPException(422, "所选设备和算法不匹配")
        return dict(row)

    def resolve_system(self, detector, project):
        system = self.deployment(detector)
        if not detector.config_id:
            return None, system
        cfg = store.config(self.db, project, detector.system_id, detector.config_id)
        system["configuration"] = {k: cfg[k] for k in ("id", "version", "format", "sha256", "content")}
        client = self.targets.get(system["endpoint"])
        return client, system

    def devices(self):
        result = []
        for key, client in self.targets.items():
            url = getattr(client or self.manual.get(key), "url", "")
            algorithms = [dict(r) for r in self.db.execute(
                "SELECT id,algorithm,name,version FROM detection_systems WHERE endpoint=? ORDER BY rowid DESC", (key,))]
            if not url and not algorithms and client is None:
                continue
            result.append(dict(key=key, name=self.device_info(key)["name"], url=url, algorithms=algorithms,
                               configured=client is not None, transport="websocket"))
        return dict(devices=result)

    def register_algorithm(self, endpoint, item):
        if endpoint not in self.targets or not (self.targets[endpoint] or endpoint in self.manual):
            raise HTTPException(422, "请先登记检测设备")
        key = uuid4().hex
        try:
            self.db.execute("""INSERT INTO detection_systems(id,algorithm,name,version,endpoint,output)
                VALUES (:id,:algorithm,:name,:version,:endpoint,'scores_and_alerts')""",
                            dict(item.model_dump(), id=key, endpoint=endpoint))
        except sqlite3.IntegrityError as exc:
            raise HTTPException(409, "该设备已登记此算法版本") from exc
        return dict(id=key, **item.model_dump())
