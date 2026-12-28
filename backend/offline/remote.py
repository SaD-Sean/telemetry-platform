"""Device-backed offline jobs. Parquet and socket work stay off the API thread."""

import asyncio
import json
from threading import Event
from time import monotonic

import numpy as np
import pyarrow.parquet as pq

from .dataset import check
from .protocol import BATCH, SCHEMA, Client, document
from .runner import batches, count_rows


def calibration_prefix(path, window, limit):
    """Include missing rows for continuity, stop at the Nth observed value."""
    count = valid = 0
    first = last = None
    for batch in batches(path, window):
        if first is None:
            first = int(batch.column(0)[0].as_py())
        batch = batch.slice(0, min(100000 - count, len(batch)))
        idx = np.flatnonzero(batch.column(1).is_valid().to_numpy(zero_copy_only=False))
        if len(idx) >= limit - valid:
            n = int(idx[limit - valid - 1]) + 1
            return count + n, first, int(batch.column(0)[n - 1].as_py())
        last = int(batch.column(0)[-1].as_py())
        count += len(batch)
        valid += len(idx)
        if count == 100000:
            break
    return count, first, last


def ranges(window, doc):
    result = {}
    for name in window.channels:
        # Only old auto-calibrated snapshots require a client-side cutoff.
        end = doc.get("calibration", {}).get(name, {}).get("end_ns")
        start = max(window.start_ns, int(end) + 1) if end is not None else window.start_ns
        check(start < window.end_ns, f"{name} 所选区间全部用于校准，请延后检测时间")
        result[name] = window.model_copy(update={"start_ns": start, "channels": [name]})
    return result


def history_start(path, first, count, lower):
    """Seek backwards by row groups, without scanning an entire long channel."""
    if count <= 0:
        return first
    file = pq.ParquetFile(path)
    start = first
    for i in reversed(range(file.num_row_groups)):
        stats = file.metadata.row_group(i).column(0).statistics
        if stats and stats.has_min_max and stats.min >= first:
            continue
        if stats and stats.has_min_max and stats.max < lower:
            break
        times = file.read_row_group(i, columns=["timestamp"]).column(0).to_numpy()
        end = int(times.searchsorted(first))
        begin = max(int(times.searchsorted(lower)),end-count)
        if end > begin:
            start = int(times[begin])
            count -= end-begin
        if not count:
            break
    return start


class RemoteJob:
    def __init__(self, target, system, index, *, cfg=None, version=None, limit=None):
        self.stop = Event()
        self.client = Client(target, system, self.stop)
        self.meta = {c["channel_id"]: c for c in index["channels"]}
        self.cfg, self.version, self.limit = cfg, version, limit
        self.progress = {"processed": 0, "alerts": 0, "elapsed": 0, "scored": 0, "stage": "连接设备"}
        self.calibrating = cfg is None

    def execute(self, folder, output, window):
        self.started = monotonic()
        try:
            return asyncio.run(self.transfer(folder, output, window))
        except TimeoutError as exc:
            raise ValueError("等待检测设备超时，请检查连接或缩小单次任务") from exc
        finally:
            self.progress["elapsed"] = monotonic() - self.started

    async def transfer(self, folder, output, window):
        client = self.client
        cap = await client.capabilities()
        init = self.calibrating
        op = "initialize" if init else "start"
        check(
            op in cap["operations"] and len(window.channels) <= cap["max_channels"],
            "不支持该操作或通道数量超过设备上限",
        )
        chunk = min(BATCH, cap["max_batch"])
        check(type(chunk) is int and chunk > 0, "设备批次上限无效")
        self.progress["stage"] = "准备数据"
        paths = {k: folder / "channels" / (k + ".parquet") for k in window.channels}
        self.progress["input_bytes"]=0
        bounds = {}
        self.progress["starts"] = {}
        if init:
            check(self.limit <= cap["max_calibration"], "超出设备校准上限")
            limits = {}
            args = {"sample_limit": self.limit, "config_version": self.version}
        else:
            doc = document(self.cfg)
            self.progress["stage"] = "校验配置"
            description = await client.validate(self.cfg)
            check("validate_config" in cap["operations"],"设备未声明配置校验能力")
            self.progress["feedback_profile"] = description.get("feedback_profile")
            inputs = description.get("inputs")
            limits = ranges(window, doc if self.cfg.get("legacy") else {})
            self.progress["input_starts"] = {}
            self.progress["preheat"] = {}
            args = {"configuration": {k:v for k,v in self.cfg.items() if k!="legacy"}}
        channels = []
        for name, path in paths.items():
            if self.stop.is_set():
                raise InterruptedError("已取消")
            meta = self.meta[name]
            check(
                meta["data_type"] in cap["data_types"]
                and meta["semantic_type"] in ("unknown", "discrete", "continuous", "boolean"),
                f"{name} 的数据类型或语义不受当前设备支持",
            )
            if init:
                n, first, end = calibration_prefix(path, window, self.limit)
                check(n > 0, f"{name} 所选范围没有校准数据")
                limits[name] = window.model_copy(update={"end_ns": end + 1})
                bounds[name] = {"start_ns": str(first), "end_ns": str(end)}
            else:
                check(inputs is None or name in inputs, f"配置未包含 {name}")
                spec = (inputs or {}).get(name,{})
                history = spec.get("history_samples",0)
                check(type(history) is int and 0<=history<=1000000, "前置样本数无效")
                lower = int(spec["after_ns"])+1 if spec.get("after_ns") is not None else -(2**63)
                first = max(lower,limits[name].start_ns)
                check(first<window.end_ns, f"{name} 无可用检测区间")
                limits[name] = limits[name].model_copy(update={"start_ns":first})
                n = count_rows(path,limits[name])
                check(n>0, f"{name} 目标区间无样本")
                before = history_start(path, first, history, lower)
                if before < first:
                    limits[name] = limits[name].model_copy(update={"start_ns":before})
                self.progress["starts"][name] = str(first)
                total = count_rows(path,limits[name]) if before<first else n
                self.progress["preheat"][name] = total-n
                n = total
            check(n > 0, f"{name} 在可检测范围内没有样本")
            channels.append(
                {
                    "channel_id": name,
                    "data_type": meta["data_type"],
                    "semantic_type": meta["semantic_type"],
                    "sample_count": n,
                }
            )
        self.progress.update(total=sum(c["sample_count"] for c in channels), ends={})
        self.progress["stage"] = "自动初始化" if init else "批量检测"
        async with client:
            await client.send(op, **client.identity, channels=channels, **args)
            ready = await client.expect("ready")
            check(ready["protocol"] == 1 and ready["max_batch"] >= chunk, "设备协议变化，请重试")
            if not init:
                check(ready["config_sha256"] == self.cfg["sha256"], "执行配置与所选版本不符")
                output.mkdir()
                sink = ResultStore(output, dict(config_version=self.cfg["version"], channels=inputs or {}))
            for info in channels:
                name = info["channel_id"]
                self.progress["channel"] = name
                seq = received = 0
                writer = None
                try:
                    if not init:
                        writer = pq.ParquetWriter(output / (name + ".parquet"), SCHEMA, compression="zstd")
                    for block in batches(paths[name], limits[name]):
                        for offset in range(0, len(block), chunk):
                            batch = block.slice(offset, chunk)
                            if seq == 0:
                                field = "starts" if init else "input_starts"
                                self.progress[field] = {
                                    **self.progress[field],
                                    name: str(batch.column(0)[0].as_py()),
                                }
                            received += len(batch)
                            self.progress["input_bytes"] += len(batch)*(9+max(1,batch.column(1).type.bit_width//8))
                            table, events = await client.block(name, seq, batch, received, init)
                            if not init:
                                writer.write_table(table)
                                sink.record(name, table, events)
                                self.progress.update(alerts=sink.alerts, scored=sink.scored)
                            seq += 1
                            self.progress.update(
                                processed=self.progress["processed"] + len(batch),
                                elapsed=monotonic() - self.started,
                            )
                    self.progress["ends"] = {**self.progress["ends"], name: str(batch.column(0)[-1].as_py())}
                    check(received == info["sample_count"], "发送点数与预估不符")
                finally:
                    if writer is not None:
                        writer.close()
            self.progress["stage"] = "等待设备确认"
            await client.send("finish")
            reply = await client.expect("configuration" if init else "completed")
        if init:
            reports = reply["reports"]
            check(set(reports) == set(paths), "设备校准报告未覆盖全部通道")
            self.progress.update(reports=reports, outcome=reply["status"])
            cfg = reply["configuration"]
            check(cfg and reply["status"] in ("ready", "partial"), "校准失败，请检查有效评分数量及分布")
            doc = document(cfg)
            expected = {k: v for k, v in bounds.items() if reports[k]["status"] == "ready"}
            check(
                cfg["version"] == self.version
                and set(doc["channels"]) == set(expected)
                and doc["calibration"] == expected,
                "设备返回配置与校准范围不符",
            )
            await client.validate(cfg)
            return cfg
        check(reply["config_sha256"] == self.cfg["sha256"], "最终配置摘要不符")
        for key in ("init_ms","compute_ms"):
            value = reply.get(key)
            if value is not None or cap.get("timing") or "initialize" not in cap["operations"]:
                check(type(value) in (float,int) and np.isfinite(value) and value>=0, "缺少有效的设备耗时")
                self.progress[key] = value
        resources = reply.get("resources")
        if isinstance(resources, dict):
            self.progress["resources"] = {
                k: v for k, v in resources.items()
                if k in ("peak_memory_bytes", "cpu_percent", "power_w")
                and type(v) in (int, float) and 0 <= v <= 1e30
            }
        return sink.complete(reply)


class ResultStore:
    """Keep an open-event index, not the entire result, in memory."""

    def __init__(self, output, doc):
        self.output, self.doc = output, doc
        self.counts = {}
        self.active = {}
        self.last_active = {}
        self.alerts = self.scored = 0

    def events(self, events, name=None):
        if not events:
            return
        with (self.output / "events.jsonl").open("a", encoding="utf-8") as stream:
            for event in events:
                key = event["channel"]
                check(
                    key in self.counts
                    and (name is None or key == name)
                    and event["config_version"] == self.doc["config_version"],
                    "告警通道或版本不符",
                )
                start = int(event["start_ns"])
                if event["kind"] == "opened":
                    check(name and key not in self.active and event["end_ns"] is None, "重复或无效告警")
                    self.active[key] = start
                    self.counts[key]["alarms"] += 1
                    self.alerts += 1
                else:
                    check(
                        event["kind"] == "closed"
                        and self.active.pop(key, None) == start
                        and int(event["end_ns"]) >= start,
                        "告警未配对",
                    )
                stream.write(json.dumps(event, ensure_ascii=False, allow_nan=False) + "\n")

    def record(self, name, table, events):
        counts = self.counts.setdefault(name, {"samples": 0, "scored": 0, "missing": 0, "alarms": 0})
        n = len(table) - table.column("score").null_count
        counts["samples"] += len(table)
        counts["scored"] += n
        counts["missing"] += int(table.column("missing").to_numpy().sum())
        self.scored += n
        # Check exact alarm boundaries, including changes across batch boundaries.
        # Skipped (not-ready) samples do not close an alarm, missing inputs do.
        stamp=table.column("timestamp").to_numpy()
        valid=table.column("ready").to_numpy() | table.column("missing").to_numpy()
        active=table.column("alarm").fill_null(False).to_numpy()[valid]
        stamp=stamp[valid]
        if len(stamp):
            previous=self.last_active.get(name)
            changes=np.flatnonzero(np.diff(active,prepend=previous is not None))
            check(len(changes)==len(events),"逐点告警与事件数量不符")
            for at,event in zip(changes,events):
                if active[at]:
                    check(event["kind"]=="opened" and int(event["start_ns"])==stamp[at],"告警起点不符")
                else:
                    check(event["kind"]=="closed" and int(event["end_ns"])==(stamp[at-1] if at else previous),
                          "告警结束点不符")
            self.last_active[name]=int(stamp[-1]) if active[-1] else None
        else:
            check(not events,"未判定的采样点不能产生新告警")
        self.events(events, name)

    def complete(self, reply):
        for event in reply["events"]:
            check(event["kind"]=="closed" and self.last_active.get(event["channel"])==int(event["end_ns"]),
                  "收尾告警与逐点状态不符")
        self.events(reply["events"])
        # Monitor also reports zero counters for configured but unselected channels.
        totals = dict(reply["channels"])
        for name in set(self.doc.get("channels", {})) - self.counts.keys():
            if name in totals:
                check(
                    totals.pop(name) == {"samples": 0, "scored": 0, "missing": 0, "alarms": 0},
                    "设备处理了未选通道",
                )
        check(
            reply["status"] == "completed"
            and reply["input_complete"] is True
            and not self.active
            and reply["config_version"] == self.doc["config_version"]
            and totals == self.counts,
            "设备结果不完整，评分或告警统计不符",
        )
        return {
            k: dict(**v, threshold=self.doc["channels"].get(k,{}).get("threshold"))
            for k, v in self.counts.items()
        }
