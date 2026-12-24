"""Common detector identifiers, configuration and adapter contracts."""

from dataclasses import dataclass
from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator


Key = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$")]


def confirm(system, ready):
    if system:
        config = system["configuration"]
        if (ready.get("system_version") != system["version"] or ready.get("config_id") != config["id"]
                or ready.get("config_sha256") != config["sha256"]):
            raise ValueError("检测端未确认系统版本与配置摘要，已停止发送")


class DetectorConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    adapter: Literal["agent", "local", "scheme", "system"]
    system_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$", exclude_if=lambda v: v is None)
    config_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$", exclude_if=lambda v: v is None)
    algorithm: Key

    @model_validator(mode="after")
    def known_local_algorithm(self):
        if (self.adapter == "system") != (self.system_id is not None) or (self.config_id and not self.system_id):
            raise ValueError("请指定设备下的算法")
        if self.adapter == "local" and self.algorithm != "startup-mad":
            raise ValueError("本地适配器仅支持 startup-mad")
        return self


class Detector(Protocol):
    """One instance per trial. submit must not block the sampling loop."""

    version: str

    async def prepare(self, run_id, rates): ...
    def submit(self, sample): ...
    async def read(self): ...
    async def finish(self, coverage, epoch): ...
    async def close(self): ...


@dataclass
class DetectionOutcome:
    predictions: list[dict]
    metrics: dict
    events: list[dict]
    event_offset: int = 0
