"""Versioned channel plans and discovery of trusted detectors."""

import json
import time
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.core import DEVICES, DirectConnection, device_channels
from backend.detectors.models import Key


Number = Annotated[int, Field(strict=True)] | Annotated[float, Field(strict=True)]


def catalog_channels():
    return {f"{sensor}.{ch['id']}": dict(sensor=sensor, device=DEVICES[sensor]["label"], **ch)
            for sensor in DEVICES for ch in device_channels(sensor)}


class Model(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid", allow_inf_nan=False)


class Parameter(Model):
    type: Literal["integer", "number"] = "number"
    default: Number
    min: Number | None = None
    max: Number | None = None

    def check(self, value):
        if self.type == "integer" and not isinstance(value, int):
            raise ValueError("需要整数")
        if (self.min is not None and value < self.min) or (self.max is not None and value > self.max):
            raise ValueError("超出参数范围")

    @model_validator(mode="after")
    def valid_default(self):
        self.check(self.default)
        return self


class Definition(Model):
    algorithm: Key
    name: str = Field(min_length=1, max_length=80)
    version: str = Field(default="", max_length=40)
    input_type: Literal["univariate", "multivariate"] = "univariate"
    output_type: Literal["anomaly_score", "residual", "alert"] = "anomaly_score"
    parameters: dict[Key, Parameter] = Field(default_factory=dict, max_length=32)
    pretrained: bool = False
    resources: str = Field(default="", max_length=240)


class Algorithm(Definition):
    endpoint: str = Field(default="default", min_length=1, max_length=64)
    additional: list[Annotated[str, Field(min_length=1, max_length=64)]] = Field(default_factory=list, max_length=64)


class Capabilities(BaseModel):
    algorithms: list[Definition] = Field(max_length=128)
    scheme_protocol: Literal[1] | None = None


class Device(Model):
    endpoint: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=80)


class Rule(Model):
    algorithm: Key
    params: dict[Key, Number] = Field(default_factory=dict, max_length=32)
    threshold: Number
    trigger_count: int = Field(default=1, strict=True, ge=1, le=10000)
    recovery_count: int = Field(default=1, strict=True, ge=1, le=10000)


class Plan(Model):
    name: str = Field(min_length=1, max_length=80)
    endpoint: str = Field(min_length=1, max_length=64)
    channels: dict[str, Rule] = Field(min_length=1, max_length=4096)
    parent: Key | None = None


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS algorithm_details (algorithm TEXT PRIMARY KEY, payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS detector_plans (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, version INTEGER NOT NULL,
            payload TEXT NOT NULL, UNIQUE(name, version));
    """)


def plan_by_id(db, key):
    row = db.execute("SELECT payload FROM detector_plans WHERE id=?", (key,)).fetchone()
    if not row:
        raise HTTPException(404, "找不到检测方案版本")
    return json.loads(row[0])


def supported(registry, endpoint, definition):
    caps = registry.device_info(endpoint)["capabilities"]
    if caps is None:
        return True
    return any(d["algorithm"] == definition["algorithm"] and
               (not definition["version"] or d["version"] == definition["version"])
               for d in caps["algorithms"])


def available(registry, plan):
    endpoint = plan["endpoint"]
    client = registry.targets.get(endpoint)
    caps = registry.device_info(endpoint)["capabilities"]
    return bool(client and (caps is None or caps["scheme_protocol"] == 1)
                and all(supported(registry, endpoint, d) for d in plan["algorithms"].values()))


def build(registry, item):
    if item.endpoint not in registry.targets:
        raise HTTPException(422, "检测设备不存在")
    definitions, channels = {}, {}
    for channel, rule in item.channels.items():
        if channel not in catalog_channels():
            raise HTTPException(422, f"未知通道 {channel}")
        d = registry.legacy.lookup(rule.algorithm)
        if item.endpoint not in [d["endpoint"], *d["additional"]] or not supported(registry, item.endpoint, d):
            raise HTTPException(422, f"{channel} 所选设备不支持该算法或版本")
        if d["input_type"] != "univariate" or d["output_type"] == "alert":
            raise HTTPException(422, "逐通道方案要求单变量分数或残差输出")
        definitions[rule.algorithm] = {k: d[k] for k in Definition.model_fields}
        if rule.params.keys() - d["parameters"].keys():
            raise HTTPException(422, f"{channel} 存在未定义的参数")
        params = {}
        for key, spec in d["parameters"].items():
            value = rule.params.get(key, spec["default"])
            try:
                Parameter(**spec).check(value)
            except ValueError as exc:
                raise HTTPException(422, f"{channel} 的 {key} {exc}") from exc
            params[key] = value
        channels[channel] = dict(rule.model_dump(), params=params)
    return dict(item.model_dump(), channels=channels, algorithms=definitions, created=time.time())


async def discover(client):
    async with DirectConnection(client.url, proxy=None,
                                compression=None, open_timeout=5, close_timeout=1) as ws:
        await ws.send(json.dumps(dict(type="capabilities", protocol=1)))
        data = json.loads(await ws.recv())
        if not isinstance(data, dict) or data.get("type") != "capabilities":
            raise ValueError("设备未返回能力清单")
    caps = Capabilities.model_validate(data)
    keys = [a.algorithm for a in caps.algorithms]
    if len(set(keys)) != len(keys) or "startup-mad" in keys:
        raise ValueError("设备返回重复或保留的算法 ID")
    return caps
