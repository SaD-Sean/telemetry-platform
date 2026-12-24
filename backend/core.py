"""Platform paths, telemetry contracts and shared WebSocket connection policy."""

from math import isfinite
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from websockets.asyncio.client import connect


ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "frontend"
DEFAULT_RUN_DIR = ROOT / "runs"


HISTORY_S = 300
SensorName = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")]
DEVICES = {}


def default_sensor():
    return next(iter(DEVICES), "")


def device_channels(name):
    return [ch for group in DEVICES[name]["groups"] for ch in group["channels"]]


class Settings(BaseModel):
    model_config = ConfigDict(extra="allow", allow_inf_nan=False)
    sensor: SensorName = Field(default_factory=default_sensor)
    sample_rate_hz: int = Field(default=10, gt=0)
    record_mode: Literal["full", "selective"] = "selective"
    episode_seconds: int | None = Field(None, gt=0)


class FaultRequest(BaseModel):
    model_config = ConfigDict(extra="allow", allow_inf_nan=False)


class Device(BaseModel):
    model_config = ConfigDict(extra="allow")
    label: str
    channels: list[SensorName] = Field(min_length=1)
    unit: str
    default_rate_hz: int = Field(gt=0)
    groups: list[dict] = Field(min_length=1)
    defaults: Settings


def validate_catalog(data):
    devices = TypeAdapter(dict[SensorName, Device]).validate_python(data)
    if not devices:
        raise ValueError("没有可用仿真设备")
    for name, device in devices.items():
        channels = [ch for group in device.groups for ch in group["channels"]]
        ids = [ch["id"] for ch in channels]
        if (device.defaults.sensor != name or device.defaults.sample_rate_hz != device.default_rate_hz
                or len(ids) != len(set(ids)) or set(ids) != set(device.channels)
                or any(not isinstance(ch["unit"], str) or type(ch.get("threshold", 0)) not in (float, int)
                       or not isfinite(ch.get("threshold", 0)) or ch.get("threshold", 0) < 0 for ch in channels)):
            raise ValueError(f"{name} 的通道或默认参数不一致")
    return {name: device.model_dump() for name, device in devices.items()}


def settings_for(sensor, overrides=None):
    values = overrides.model_dump(exclude_unset=True) if overrides else {}
    return Settings.model_validate({**DEVICES[sensor]["defaults"], **values, "sensor": sensor})


class DirectConnection(connect):
    def process_redirect(self, exc):
        return exc  # Never forward credentials or telemetry to a redirect target.
