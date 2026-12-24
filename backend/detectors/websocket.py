"""One WebSocket per trial, with input and alert validation. No retry of partial runs."""

import asyncio
from dataclasses import dataclass
from datetime import datetime
import json
import math
from urllib.parse import urlsplit

from backend.core import DirectConnection, device_channels
from backend.detectors.models import DetectionOutcome, confirm
from backend.evaluation.adapter import channel_id


def stream_inputs(rates):
    return [dict(device_id=sensor, sensor=sensor, sample_rate_hz=rate,
                 channels={ch["id"]: {"unit": ch["unit"]} for ch in device_channels(sensor)})
            for sensor, rate in rates.items()]


def verify_trial_input(task, sessions):
    devices = {row["device_id"]: row for row in task["inputs"]}
    if set(devices) != sessions.keys():
        raise RuntimeError("Agent 返回的设备与任务声明不一致")
    for sensor, (sid, _rate, count) in sessions.items():
        row = devices[sensor]
        if (row.get("session_id") != sid or row.get("received_samples") != count
                or row.get("processed_samples") != count):
            raise RuntimeError(f"Agent {sensor} 输入不完整：预期 {count}，收到 {row.get('received_samples')}，"
                               f"处理 {row.get('processed_samples')}；{task.get('last_input_error') or '请检查 WebSocket 输入'}")
    if task.get("input_complete") is not True:
        raise RuntimeError("Agent 报告有缺帧")


def alert_interval(result, sessions, epoch):
    """Return a stable alert key and the interval on the device's sample grid."""
    kind = result["kind"]
    if kind not in {"opened", "closed"}:
        raise ValueError("Agent 返回未知告警类型")
    device, _, channel = result["channel"].partition(".")
    if device not in sessions or channel not in {ch["id"] for ch in device_channels(device)}:
        raise ValueError(f"Agent 告警通道不匹配：{result['channel']}")
    session_id, rate, count = sessions[device]
    source = result.get("source") or {}
    if source.get("session_id", session_id) != session_id:
        raise ValueError("Agent 告警不属于本轮会话")

    def seq_at(text):
        stamp = datetime.fromisoformat(text)
        if stamp.utcoffset() is None:
            raise ValueError("Agent 告警时间缺少时区")
        position = (stamp.timestamp() - epoch) * rate
        seq = round(position)
        if not 0 <= seq < count or abs(position - seq) > 0.0001:
            raise ValueError(f"Agent 告警时间不在本轮采样点上：{text}")
        return seq

    start = seq_at(result["start"])
    end = seq_at(result["end"]) if kind == "closed" else None
    if end is not None and end < start:
        raise ValueError("Agent 告警的结束时间无效")
    return (result["execution_id"], device, channel, start), dict(
        channel=channel, start_s=epoch + start / rate, end_s=None if end is None else epoch + (end + 1) / rate)


def trial_predictions(results, sessions, epoch):
    alerts, metrics = {}, []
    for result in results:
        if result["type"] == "metrics":
            metrics.append(result)
            continue
        if result["type"] != "alert" or result["kind"] not in {"opened", "closed"}:
            raise ValueError("Agent 返回未知结果类型")
        key, interval = alert_interval(result, sessions, epoch)
        alerts.setdefault(key, None)
        if result["kind"] == "closed":
            if alerts[key] is not None and alerts[key] != interval:
                raise ValueError("Agent 告警的结束时间无效或冲突")
            alerts[key] = interval

    output = []
    for (_, device, channel, _), interval in alerts.items():
        if interval is None:
            raise RuntimeError("Agent 任务结束后仍有未关闭告警")
        output.append(dict(interval, channel=channel_id(device, channel)))
    final = [item for item in metrics if item.get("final") is True]
    if len(final) != 1:
        raise RuntimeError("Agent 未返回唯一的最终性能指标，不能确认检测已收尾")
    return sorted(output, key=lambda item: (item["start_s"], item["channel"], item["end_s"])), final[0]


@dataclass(frozen=True)
class StreamTarget:
    url: str

    def __post_init__(self):
        parts = urlsplit(self.url)
        if (parts.scheme not in ("ws", "wss") or not parts.hostname or parts.username is not None
                or parts.query or parts.fragment or parts.port == 0):
            raise ValueError("WebSocket 地址需使用 ws 或 wss，不能包含凭据、查询或片段")


class StreamDetector:
    system = None
    scheme = None
    socket = None
    writer = reader = None
    finishing = False

    def __init__(self, target, config):
        self.url = target.url
        self.algorithm = self.version = config.algorithm
        self.queue = asyncio.Queue(maxsize=2048)
        self.pending = []
        self.events_read = 0
        self.for_evaluation = []
        self.sessions = {}

    async def send(self, kind, **body):
        await self.socket.send(json.dumps(dict(type=kind, stream_id=self.stream, **body), allow_nan=False))

    async def receive(self):
        msg = json.loads(await self.socket.recv())
        if not isinstance(msg, dict) or msg.get("stream_id") != self.stream:
            raise ValueError("WebSocket 实验编号不匹配")
        if msg.get("type") == "error":
            raise ValueError(str(msg.get("message", "检测设备报错"))[:300])
        return msg

    async def prepare(self, run_id, rates):
        self.stream = run_id
        inputs = stream_inputs(rates)
        self.inputs = {row["sensor"]: row["channels"] for row in inputs}
        self.rates = rates
        self.first_time = {}
        self.last_score = {}
        self.last_status = {}
        self.socket = await DirectConnection(self.url, proxy=None,
                                             open_timeout=8, close_timeout=2, compression=None)
        async with asyncio.timeout(15):
            args = dict(algorithm_id=self.algorithm)
            if self.system:
                args.update(system_version=self.system["version"], configuration=self.system["configuration"])
            if self.scheme:
                args.update(algorithm_id="channel-plan", scheme=self.scheme)
            await self.send("start", protocol=1, inputs=inputs, **args)
            msg = await self.receive()
            confirm(self.system, msg)
            if self.scheme and msg.get("scheme_id") != self.scheme["id"]:
                raise ValueError("检测端未确认方案版本")
            if msg.get("type") != "ready" or msg.get("protocol") != 1:
                raise ValueError("WebSocket 检测器未就绪或协议不匹配")
        self.writer = asyncio.create_task(self.write_loop())
        self.reader = asyncio.create_task(self.read_loop())

    def submit(self, sample):
        for worker in (self.writer, self.reader):
            if worker.done():
                raise ValueError(f"WebSocket 传输中断：{worker.exception() or '设备提前结束'}")
        self.first_time.setdefault(sample["sensor"], sample["t_s"])
        self.sessions[sample["sensor"]] = (sample["session_id"], sample["seq"])
        try:
            self.queue.put_nowait(dict(sample, device_id=sample["sensor"]))
        except asyncio.QueueFull as exc:
            raise ValueError("WebSocket 发送积压超限，本轮终止") from exc

    async def write_loop(self):
        while (sample := await self.queue.get()) is not None:
            batch = [sample]
            while len(batch) < 32 and not self.queue.empty():
                sample = self.queue.get_nowait()
                if sample is None:
                    await self.send("telemetry", samples=batch)
                    return
                batch.append(sample)
            await self.send("telemetry", samples=batch)

    def validate_score(self, result):
        sensor, _, channel = result["channel"].partition(".")
        session, last = self.sessions[sensor]
        ready, value = result["ready"], result["value"]
        if (channel not in self.inputs[sensor] or result["session_id"] != session
                or type(result["seq"]) is not int
                or not self.last_score.get(result["channel"], -1) < result["seq"] <= last
                or not math.isclose(result["timestamp"], self.first_time[sensor] + result["seq"] / self.rates[sensor],
                                    rel_tol=0, abs_tol=1e-5)
                or type(ready) is not bool or (not ready and value is not None)
                or (ready and (type(value) not in (int, float) or not math.isfinite(value)))):
            raise ValueError("WebSocket 评分的通道、序号或有效性错误")

        self.last_score[result["channel"]] = result["seq"]

    def validate_status(self, result):
        name = result["channel"]
        sensor, _, field = name.partition(".")
        session, last = self.sessions[sensor]
        seq = result["seq"]
        if (field not in self.inputs[sensor] or result["session_id"] != session
                or type(seq) is not int or not self.last_status.get(name, -1) < seq <= last
                or type(result["timestamp"]) not in (float, int)
                or not math.isclose(result["timestamp"], self.first_time[sensor] + seq / self.rates[sensor],
                                    rel_tol=0, abs_tol=1e-5)
                or result["status"] not in ("warmup", "running", "interrupted", "error")
                or type(result["valid"]) is not bool
                or (result["valid"] and result["status"] != "running")):
            raise ValueError("检测运行状态无效")
        self.last_status[name] = seq

    async def read_loop(self):
        while True:
            msg = await self.receive()
            if msg["type"] == "completed" and self.finishing:
                return msg
            if msg["type"] != "results" or not isinstance(msg["items"], list):
                raise ValueError("WebSocket 检测器返回了意外消息")
            for result in msg["items"]:
                if (self.scheme and result["type"] in {"score", "alert", "status"}
                        and result["channel"] not in self.scheme["channels"]):
                    raise ValueError("检测结果含方案外通道")
                if result["type"] == "score":
                    self.validate_score(result)
                elif result["type"] == "status":
                    self.validate_status(result)
                elif result["type"] in ("metrics", "alert"):
                    self.for_evaluation.append(result)
                else:
                    raise ValueError("不支持的 WebSocket 结果类型")
                if len(self.pending) >= 50000:
                    raise ValueError("WebSocket 结果积压超限")
                self.pending.append(result)

    async def read(self):
        batch, self.pending = self.pending, []
        self.events_read += len(batch)
        return batch

    async def finish(self, coverage, epoch):
        async with asyncio.timeout(20):
            if not self.writer.done():
                await self.queue.put(None)
            await self.writer
            if self.reader.done():
                await self.reader
                raise ValueError("WebSocket 任务提前结束")
            self.finishing = True
            await self.send("finish", final_seq={k: n - 1 for k, (_, _, n) in coverage.items()})
            status = await self.reader
        verify_trial_input(status, coverage)
        if status["result_count"] != self.events_read + len(self.pending):
            raise ValueError("WebSocket 结果计数不一致")
        self.version = f"{self.algorithm}/{status['algorithm_version']}"
        alerts, metrics = trial_predictions(self.for_evaluation, coverage, epoch)
        return DetectionOutcome(alerts, metrics, self.pending, event_offset=self.events_read)

    async def close(self):
        workers = [task for task in (self.writer, self.reader) if task]
        for worker in workers:
            worker.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
        if self.socket:
            await self.socket.close()
