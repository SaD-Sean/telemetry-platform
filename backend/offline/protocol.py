"""Offline v1, one outstanding ns-le-v1 block. No resampling or retry."""

import asyncio
import hashlib
import json
import struct
from urllib.parse import urlsplit
from uuid import uuid4

import numpy as np
import pyarrow as pa

from backend.core import DirectConnection

from .dataset import check

BATCH = 8192
OUTPUT = np.dtype([("timestamp", "<i8"), ("score", "<f8"), ("flags", "u1")])
SCHEMA = pa.schema(
    [
        ("timestamp", pa.int64()),
        ("score", pa.float64()),
        ("alarm", pa.bool_()),
        ("ready", pa.bool_()),
        ("missing", pa.bool_()),
    ]
)


class Preempted(Exception):
    """An online task took precedence on the device."""


def offline_url(url):
    parts = urlsplit(url)
    check(parts.path in ("", "/", "/v1/stream", "/v1/offline"), "设备未使用标准 WebSocket 路径")
    return parts._replace(path="/v1/offline").geturl()


def document(cfg):
    check(cfg["format"] == "json", "远端离线检测需要 JSON 配置")
    raw = cfg["content"].encode()
    check(0 < len(raw) <= 262144 and hashlib.sha256(raw).hexdigest() == cfg["sha256"], "配置大小或摘要不正确")
    doc = json.loads(raw)
    check(isinstance(doc, dict), "配置须为 JSON 对象")
    json.dumps(doc,allow_nan=False)
    return doc


def packet(header, batch):
    values = batch.column(1)
    dtype = np.dtype(values.type.to_pandas_dtype()).newbyteorder("<")
    rows = np.empty(len(batch), dtype=[("time", "<i8"), ("valid", "u1"), ("value", dtype)])
    rows["time"] = batch.column(0).to_numpy()
    rows["valid"] = values.is_valid().to_numpy(zero_copy_only=False)
    # Filling before conversion avoids Arrow converting nullable uint64 to double.
    rows["value"] = values.fill_null(False if dtype.kind == "b" else 0).to_numpy(zero_copy_only=False)
    raw = json.dumps(header, separators=(",", ":")).encode()
    return struct.pack("<I", len(raw)) + raw + rows.tobytes()


def result(frame, batch):
    check(len(frame) >= 4, "结果帧过短")
    (size,) = struct.unpack_from("<I", frame)
    check(0 < size <= 4096 and len(frame) == 4 + size + len(batch) * OUTPUT.itemsize, "结果帧长度不符")
    header = json.loads(frame[4 : 4 + size])
    rows = np.frombuffer(frame, dtype=OUTPUT, offset=4 + size)
    check(np.array_equal(rows["timestamp"], batch.column(0).to_numpy()), "评分时间戳与输入不符")
    flags = rows["flags"]
    valid = (flags & 1) != 0
    missing = flags == 4
    check(
        np.isin(flags, [0, 1, 3, 4]).all()
        and not np.isinf(rows["score"][valid]).any()
        and np.array_equal(missing, batch.column(1).is_null().to_numpy(zero_copy_only=False)),
        "设备返回无效分数或缺失标志",
    )
    table = pa.Table.from_arrays(
        [
            batch.column(0),
            pa.array(rows["score"], mask=~valid | np.isnan(rows["score"])),
            pa.array(flags == 3, mask=~valid),
            pa.array(valid),
            pa.array(missing),
        ],
        schema=SCHEMA,
    )
    return header, table


class Client:
    def __init__(self, target, system, stop):
        self.url = offline_url(target.url)
        self.identity = {
            "protocol": 1,
            "algorithm_id": system["algorithm"],
            "system_version": system["version"],
        }
        self.stop = stop

    async def __aenter__(self):
        self.stream = uuid4().hex
        self.ws = await DirectConnection(
            self.url, proxy=None, compression=None, open_timeout=6, close_timeout=2
        )
        return self

    async def __aexit__(self, *_):
        await self.ws.close()

    async def send(self, kind, **fields):
        await self.ws.send(json.dumps(dict(type=kind, stream_id=self.stream, **fields), allow_nan=False))

    async def read(self):
        async with asyncio.timeout(130):
            while not self.stop.is_set():
                try:
                    frame = await asyncio.wait_for(self.ws.recv(), 0.25)
                    break
                except TimeoutError:
                    continue
            else:
                await self.send("cancel")
                raise InterruptedError("已取消")
        if isinstance(frame, bytes):
            return frame
        msg = json.loads(frame)
        check(isinstance(msg, dict) and msg.get("stream_id") == self.stream, "响应任务编号不符")
        if msg["type"] == "error":
            if msg.get("code") == "busy":
                raise ValueError("设备有在线或离线任务运行中，请稍后重试")
            raise ValueError("设备拒绝请求 · " + str(msg.get("message", "未知错误"))[:240])
        if msg["type"] == "cancelled":
            raise Preempted(
                "在线检测优先，设备已中断离线任务"
                if msg.get("reason") == "online_priority"
                else "设备中断了任务"
            )
        return msg

    async def expect(self, kind):
        msg = await self.read()
        check(isinstance(msg, dict) and msg["type"] == kind, "未收到预期的 " + kind)
        return msg

    async def capabilities(self):
        async with self:
            await self.send("capabilities", **self.identity)
            info = await self.expect("capabilities")
            check(
                all(info.get(k) == v for k, v in self.identity.items())
                and info.get("encoding") == "ns-le-v1",
                "设备算法、版本或离线协议与实验不匹配",
            )
            return info

    async def defaults(self, channels):
        async with self:
            await self.send("get_configuration", **self.identity, channels=channels)
            answer = await self.expect("configuration")
            check(all(answer.get(k)==v for k,v in self.identity.items()), "默认配置来源不匹配")
            document(answer)
            return answer

    async def validate(self, cfg):
        async with self:
            await self.send("validate_config", **self.identity, configuration={k:v for k,v in cfg.items() if k!="legacy"})
            result = await self.expect("validated")
            check(result["config_sha256"] == cfg["sha256"], "设备校验摘要不符")
            return result

    async def block(self, name, seq, batch, received, calibrating):
        if self.stop.is_set():
            await self.send("cancel")
            raise InterruptedError("已取消")
        key = {"stream_id": self.stream, "channel_id": name, "batch_id": seq, "count": len(batch)}
        kind = "calibration_data" if calibrating else "data"
        await self.ws.send(packet(dict(type=kind, **key), batch))
        events = []
        while True:
            msg = await self.read()
            binary = isinstance(msg, bytes)
            if binary:
                msg, table = result(msg, batch)
            check(
                all(msg.get(k) == v for k, v in key.items()) and msg.get("received") == received,
                "通道、批次或设备确认点数不符",
            )
            if calibrating:
                check(not binary and msg["type"] == "progress", "校准数据未确认")
                return None, []
            if binary:
                check(msg["type"] == "result" and msg["event_count"] == len(events), "告警事件数不符")
                return table, events
            check(msg["type"] == "events" and 1 <= len(msg["items"]) <= 128, "非法告警响应")
            events.extend(msg["items"])
            check(len(events) <= len(batch), "单块告警数量异常")
