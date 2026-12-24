"""Loopback-only reference peer for the telemetry WebSocket protocol."""
import argparse
import hashlib
import asyncio
from datetime import datetime, timezone
import json
from time import monotonic

from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed


def stamp(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


async def demo_peer(ws, threshold=0.002):
    if ws.request.path != "/v1/stream":
        await ws.close(1008, "unknown path")
        return
    stream = None

    async def send(kind, **body):
        await ws.send(json.dumps(dict(type=kind, stream_id=stream, **body), allow_nan=False))

    try:
        async with asyncio.timeout(10):
            start = json.loads(await ws.recv())
        if start.get("type") == "capabilities":
            await send("capabilities", scheme_protocol=1, algorithms=[
                dict(algorithm="delta-demo", name="相邻点差值演示", version="1",
                     parameters={"gain": dict(type="number", default=1, min=0.01, max=100)}),
                dict(algorithm="absolute-demo", name="绝对值演示", version="1")])
            return
        stream = start["stream_id"]
        scheme = start.get("scheme")
        if start["type"] != "start" or start["protocol"] != 1:
            raise ValueError("协议不匹配")
        ack = {}
        if "configuration" in start:
            cfg = start["configuration"]
            digest = hashlib.sha256(cfg["content"].encode()).hexdigest()
            if (start["algorithm_id"] != "monitor-demo" or start["system_version"] != "1.0"
                    or digest != cfg["sha256"] or cfg["format"] != "json"):
                raise ValueError("演示端仅接受 monitor-demo 1.0 的 JSON 配置")
            rules = json.loads(cfg["content"])["channels"]
            expected = {i["sensor"]+"."+k for i in start["inputs"] for k in i["channels"]}
            if set(rules) != expected:
                raise ValueError("配置未覆盖当前实验通道")
            for name, rule in rules.items():
                if rule.get("algorithm") not in {"delta-demo", "absolute-demo"}:
                    raise ValueError("演示端不支持此子算法")
                rule.setdefault("threshold", threshold)
                rule.setdefault("params", {})
                for key in ("trigger_count", "recovery_count"):
                    if type(rule.setdefault(key, 1)) is not int or rule[key] < 1:
                        raise ValueError("告警计数无效")
            ack = dict(system_version="1.0", config_id=cfg["id"], config_sha256=digest)
            scheme = {"channels": rules}
        elif scheme:
            rules = scheme["channels"]
            if start["algorithm_id"] != "channel-plan" or any(
                r["algorithm"] not in {"delta-demo", "absolute-demo"} for r in rules.values()
            ):
                raise ValueError("模拟设备不支持该方案")
        elif start["algorithm_id"] != "delta-demo" and start["algorithm_id"] != "absolute-demo":
            raise ValueError("不支持该算法")
        streak = {}
        channels = {i["sensor"]: i["channels"] for i in start["inputs"]}
        devices, previous, opened = {}, {}, {}
        count = points = 0
        await send("ready", protocol=1, scheme_id=scheme.get("id") if scheme else None, **ack)
        begin = last_metrics = monotonic()
        async for frame in ws:
            msg = json.loads(frame)
            if msg["stream_id"] != stream:
                raise ValueError("实验编号错误")
            if msg["type"] == "finish":
                expected = {name: item["received_samples"] - 1 for name, item in devices.items()}
                if msg["final_seq"] != expected or devices.keys() != channels.keys():
                    raise ValueError("设备缺失或终止序号不一致")
                results = [dict(event, kind="closed", end=last) for event, last in opened.values()]
                results.append(dict(type="metrics", final=True, points=points,
                                    channel_points_per_second=points / max(.001, monotonic() - begin)))
                await send("results", items=results)
                await send("completed", algorithm_version=ack.get("system_version", "1"), input_complete=True,
                           inputs=list(devices.values()), result_count=count + len(results))
                return
            if msg["type"] != "telemetry":
                raise ValueError("未知消息")
            items = []
            for sample in msg["samples"]:
                sensor, sid, seq = sample["sensor"], sample["session_id"], sample["seq"]
                if {"faults", "is_anomaly", "detected_axes"}.intersection(sample):
                    raise ValueError("不得发送真值")
                state = devices.setdefault(sensor, dict(device_id=sensor, session_id=sid,
                                                        received_samples=0, processed_samples=0))
                if state["session_id"] != sid or state["received_samples"] != seq:
                    raise ValueError("采样乱序或会话不匹配")
                state["received_samples"] += 1
                for key in channels[sensor]:
                    name = f"{sensor}.{key}"
                    if scheme and name not in rules:
                        continue
                    rule = rules[name] if scheme else dict(algorithm=start["algorithm_id"], params={},
                        threshold=threshold, trigger_count=1, recovery_count=1)
                    current = sample["values"].get(key)
                    prev = previous.get(name)
                    previous[name] = current
                    absolute = rule["algorithm"] == "absolute-demo"
                    valid = current is not None and (absolute or prev is not None)
                    value = None
                    if valid:
                        value = abs(current) if absolute else abs(current - prev) * rule["params"].get("gain", 1)
                    items.append(dict(type="score", channel=name, session_id=sid, seq=seq,
                                      timestamp=sample["t_s"], ready=valid, value=value))
                    points += 1
                    if not valid:
                        streak[name] = 0
                        continue
                    high = value > rule["threshold"]
                    n = streak.get(name, 0)
                    streak[name] = max(n, 0) + 1 if high else min(n, 0) - 1
                    if high and (name in opened or streak[name] >= rule["trigger_count"]):
                        date = stamp(sample["t_s"])
                        if name not in opened:
                            event = dict(type="alert", kind="opened", execution_id=stream, channel=name,
                                         source=dict(session_id=sid), start=date)
                            items.append(event)
                        else:
                            event, _ = opened[name]
                        opened[name] = event, date
                    elif name in opened and -streak[name] >= rule["recovery_count"]:
                        event, last = opened.pop(name)
                        items.append(dict(event, kind="closed", end=last))
                state["processed_samples"] += 1
            now = monotonic()
            if now - last_metrics >= 1:
                items.append(dict(type="metrics", final=False, points=points,
                                  channel_points_per_second=points / (now - begin)))
                last_metrics = now
            await send("results", items=items)
            count += len(items)
    except ConnectionClosed:
        return
    except (ValueError, TypeError, KeyError, TimeoutError) as exc:
        await send("error", message=str(exc))


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18765)
    parser.add_argument("--threshold", type=float, default=0.002)
    args = parser.parse_args()
    async with serve(lambda ws: demo_peer(ws, args.threshold), "127.0.0.1", args.port, compression=None):
        print(f"delta-demo: ws://127.0.0.1:{args.port}/v1/stream", flush=True)
        await asyncio.Future()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
