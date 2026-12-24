"""Platform-owned session clock, persistence and simulation API client."""

import asyncio
from collections import deque
from contextlib import contextmanager
import json
from math import ceil, floor
import os
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4

from fastapi import HTTPException
from websockets.exceptions import WebSocketException

from backend.core import (
    DEVICES,
    DirectConnection,
    HISTORY_S,
    Settings,
    device_channels,
    settings_for,
    validate_catalog,
)
from backend.storage.recorder import CsvRecorder, RunHistory


def service_url():
    base = os.getenv("SIMULATION_URL", "http://127.0.0.1:18102").rstrip("/")
    url = urlsplit(base)
    if (url.scheme not in ("http", "https") or not url.hostname or url.username is not None
            or url.query or url.fragment):
        raise ValueError("无效的 SIMULATION_URL")
    return base


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch(path):
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(service_url() + path, timeout=4) as response:
            return response.read()
    except OSError as exc:
        raise HTTPException(503, "仿真服务暂不可用，请检查 SIMULATION_URL") from exc


async def discover(can_replace=lambda: True):
    try:
        raw = await asyncio.to_thread(fetch, "/v1/devices")
        catalog = validate_catalog(json.loads(raw))
    except (KeyError, ValueError, TypeError) as exc:
        raise HTTPException(502, "仿真服务设备目录格式无效") from exc
    # Publish only a complete snapshot. Never mutate it during a trial.
    if catalog != DEVICES and can_replace():
        DEVICES.clear()
        DEVICES.update(catalog)


def validate_settings(settings):
    request = Request(service_url() + "/v1/settings/validate",
                      data=settings.model_dump_json().encode(), headers={"Content-Type": "application/json"})
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=5) as response:
            normalized = Settings.model_validate_json(response.read())
        if normalized.sensor != settings.sensor or normalized.episode_seconds != settings.episode_seconds:
            raise ValueError("仿真服务更改了设备或时长")
        return normalized
    except HTTPError as exc:
        if exc.code == 422:
            try:
                detail = json.loads(exc.read()).get("detail", [])
            except (ValueError, AttributeError):
                raise HTTPException(502, "仿真参数校验响应无效") from exc
            message = ("；".join(f"{(e.get('loc') or ['settings'])[-1]} {e.get('msg', '')}"
                                for e in detail if isinstance(e, dict)) if isinstance(detail, list) else str(detail))
            raise HTTPException(422, message[:400]) from exc
        raise HTTPException(502, "仿真参数校验服务不可用") from exc
    except (OSError, ValueError) as exc:
        raise HTTPException(503, "仿真服务暂不可用或响应无效") from exc


async def open_session(settings, sid, epoch):
    url = service_url().replace("http", "ws", 1) + "/v1/session"
    socket = await DirectConnection(url, proxy=None, open_timeout=5, close_timeout=1, compression=None)
    try:
        await socket.send(json.dumps(dict(type="start", protocol=1, session_id=sid,
                                          epoch=epoch, settings=settings.model_dump()), allow_nan=False))
        async with asyncio.timeout(30):
            ready = json.loads(await socket.recv())
        if ready.get("type") != "ready" or ready["session_id"] != sid:
            raise ValueError(ready.get("error", "仿真会话未就绪"))
        meta = DEVICES[settings.sensor]
        if ready["channels"] != meta["channels"] or ready["unit"] != meta["unit"]:
            raise ValueError("设备通道与平台协议不一致")
        return socket, ready
    except BaseException:
        await socket.close()
        raise


@contextmanager
def batch_start():
    """Release the clocks together after the last device has connected."""
    gate = asyncio.Event()
    try:
        yield gate
    finally:
        gate.set()


def create_sessions(settings, folder, *, sample_sink, run_closed, names):
    return {name: SimulationSession(settings_for(name, settings if settings and settings.sensor == name else None),
                                    CsvRecorder(folder), sample_sink, run_closed) for name in names}


class SimulationSession:
    def __init__(self, settings, recorder, sample_sink, run_closed):
        self.settings, self.recorder = settings, recorder
        self.sample_sink, self.run_closed = sample_sink, run_closed
        self.run_id = self.task = self.history = self.next_settings = self.error = None
        self.epoch = self.seq = self.revision = 0
        self.samples = deque()
        self.status = "idle"
        self.backend = "仿真服务"
        self.changed = asyncio.Event()
        self.running = asyncio.Event()
        self.starting = False
        self.lock = asyncio.Lock()

    def notify(self, status_changed=False):
        if status_changed:
            self.revision += 1
        previous = self.changed
        self.changed = asyncio.Event()
        previous.set()

    def snapshot(self):
        sensor = self.settings.sensor
        return dict(status=self.status, settings=self.settings.model_dump(),
                    next_settings=self.next_settings.model_dump() if self.next_settings else None,
                    run_id=self.run_id, epoch=self.epoch, history_s=HISTORY_S, sensor=sensor,
                    device=DEVICES[sensor], channels=DEVICES[sensor]["channels"], unit=DEVICES[sensor]["unit"],
                    backend=self.backend, recording=self.recorder.active_name, error=self.error)

    async def start(self, settings, epoch=None, gate=None):
        if self.starting:
            raise HTTPException(409, "设备正在启动")
        self.starting = True
        sid = uuid4().hex
        epoch = time.time() if epoch is None else epoch
        socket = None
        try:
            socket, ready = await open_session(settings, sid, epoch)
            self.stop()
            self.close_history()
            self.history = RunHistory()
            if settings.record_mode == "full":
                self.record(settings.sensor)
            self.settings, self.run_id, self.epoch = settings, sid, epoch
            self.backend, self.error, self.seq = ready["backend"], None, 0
            self.samples = deque(maxlen=HISTORY_S * settings.sample_rate_hz + 1)
            self.socket = socket
            self.running.set()
            self.status = "running"
            self.task = asyncio.create_task(self.clock(socket, gate))
            socket = None
            self.notify(True)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (WebSocketException, OSError) as exc:
            raise HTTPException(503, f"无法启动仿真服务：{exc}") from exc
        finally:
            self.starting = False
            if socket:
                await socket.close()

    def record(self, sensor):
        meta = DEVICES[sensor]
        units = {channel["id"]: channel["unit"] for channel in device_channels(sensor)}
        self.recorder.start(sensor, meta["channels"], meta["unit"], units)

    def pause(self):
        if self.status != "running":
            raise ValueError("当前没有正在运行的仿真")
        self.running.clear()
        self.status = "paused"
        self.notify(True)

    def resume(self):
        if self.status != "paused":
            raise ValueError("当前不能继续仿真")
        self.running.set()
        self.status = "running"
        self.notify(True)

    def stop(self):
        if self.status not in ("running", "paused"):
            return
        if self.task and self.task is not asyncio.current_task():
            self.task.cancel()
            asyncio.create_task(self.socket.close())
        self.status = "stopped"
        try:
            self.recorder.stop()
        finally:
            if self.run_closed:
                self.run_closed(self.run_id)
            self.notify(True)

    async def manual(self, spec):
        async with self.lock:
            if self.status != "running":
                raise HTTPException(409, "请先启动或继续仿真")
            try:
                async with asyncio.timeout(5):
                    await self.socket.send(json.dumps(dict(type="fault", spec=spec.model_dump())))
                    result = json.loads(await self.socket.recv())
                if result["type"] != "fault":
                    raise HTTPException(409, result.get("error", "故障注入失败"))
                return result["fault"]
            except (WebSocketException, OSError) as exc:
                raise HTTPException(503, "仿真服务未响应") from exc

    async def clock(self, socket, gate):
        if gate:
            await gate.wait()
        interval = 1 / self.settings.sample_rate_hz
        deadline = time.monotonic()
        try:
            while True:
                await self.running.wait()
                await asyncio.sleep(max(0, deadline - time.monotonic()))
                async with self.lock:
                    if not self.running.is_set():
                        continue
                    async with asyncio.timeout(10):
                        await socket.send(json.dumps(dict(type="next", seq=self.seq)))
                        message = json.loads(await socket.recv())
                    if message["type"] != "sample":
                        raise ValueError(message.get("error", "无效的仿真响应"))
                    sample = message["sample"]
                    if (sample["seq"] != self.seq or sample["run_id"] != self.run_id
                            or sample["sensor"] != self.settings.sensor
                            or abs(sample["t_s"] - self.epoch - self.seq * interval) > 1e-5):
                        raise ValueError("仿真数据序号、时间或会话不匹配")
                    if sample["values"].keys() != set(DEVICES[self.settings.sensor]["channels"]):
                        raise ValueError("仿真数据通道不匹配")
                    self.history.append(sample)
                    self.samples.append(sample)
                    self.seq += 1
                    self.recorder.write(sample)
                    if self.sample_sink:
                        self.sample_sink(sample)
                    self.notify()
                if self.settings.episode_seconds and self.seq >= self.settings.episode_seconds * self.settings.sample_rate_hz:
                    break
                deadline = max(deadline + interval, time.monotonic() - interval)
        except Exception as exc:
            self.error = f"仿真链路中断：{exc}"[:400]
        finally:
            if socket is self.socket:
                self.stop()
            await socket.close()


    def close_history(self):
        if self.history is not None:
            self.history.close()
            self.history = None

    def playback(self, start_s: float, end_s: float) -> list[dict]:
        if self.history is None or not self.seq:
            return []
        rate = self.settings.sample_rate_hz
        newest = self.epoch + (self.seq - 1) / rate
        if start_s > newest:
            return []
        # Include the adjacent sample on either side so lines reach the plot edges.
        return self.history.read(max(0, floor((start_s - self.epoch) * rate) - 1),
                                 min(self.seq - 1, ceil((min(end_s, newest) - self.epoch) * rate) + 1))

    def selective_recording(self, enabled: bool):
        if self.settings.record_mode != "selective" or self.status not in ("running", "paused"):
            raise ValueError("请先用选择性录制模式启动仿真")
        if enabled and self.status != "running":
            raise ValueError("请先继续仿真，再开始录制")
        if enabled and not self.recorder.active_name:
            self.record(self.settings.sensor)
        elif not enabled:
            self.recorder.stop()
        self.notify(True)


def perform(operation, *args):
    try:
        return operation(*args)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(500, exc.strerror or str(exc) or type(exc).__name__) from exc
