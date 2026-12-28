"""Channel-event evaluation. Input iterators stay full resolution and batch bounded."""

from collections import defaultdict

import numpy as np

from .review import Segments, _merge, _slices

SCHEME = {"id": "standard", "version": "1", "params": {}}


def metrics(channels):
    events = [e for c in channels.values() for e in c["events"]]
    alarms = [a for c in channels.values() for a in c["alarms"]]
    hits = sum(e["status"] == "hit" for e in events)
    misses = sum(e["status"] == "miss" for e in events)
    correct = sum(a["status"] == "correct" for a in alarms)
    false = sum(a["status"] == "false" for a in alarms)
    p = correct / (correct + false) if correct + false else None
    r = hits / (hits + misses) if hits + misses else None
    f = None if None in (p, r) else (2 * p * r / (p + r) if p + r else 0)
    return dict(hit=hits, miss=misses, correct=correct, false=false, precision=p, recall=r, f1=f)


def mask(times, spans):
    out = np.zeros(len(times), dtype=bool)
    for piece in _slices(times, spans):
        out[piece] = True
    return out


def evaluate(data, params):
    """One channel. Multi-span labels and uninterrupted alarms are each counted once."""
    if params:
        raise ValueError("标准评估 v1 不接受额外参数")
    name = data["channel"]
    labels, regions = defaultdict(list), defaultdict(list)
    for key, kind, a, b in data["labels"]:
        regions[kind].append((a, b))
        if kind == "anomaly":
            labels[key].append((a, b))
    regions = {k: _merge(v) for k, v in regions.items()}
    events = {
        k: dict(event_id=k, label_id=f"{name}:{k}", valid=0, covered=0, alarm_ids=[], spans=_merge(v))
        for k, v in labels.items()
    }
    pieces = {
        k: Segments(2**63 - 1)
        for k in (
            "valid",
            "missing",
            "warmup",
            "gap",
            "unknown",
            "normal",
            "hit",
            "uncovered",
            "alarm",
            "judged",
        )
    }
    scored = valid_count = normal_count = rows = 0
    common = data.get("common")
    for batch in data["samples"]:
        times = batch.column("timestamp").to_numpy()
        rows += len(times)
        has_score = batch.column("score").is_valid().to_numpy(zero_copy_only=False)

        def flags(key):
            return batch.column(key).fill_null(False).to_numpy(zero_copy_only=False)

        if "ready" in batch.schema.names:
            ready, missing = flags("ready"), flags("missing")
        elif data.get("legacy_mad"):
            ready, missing = has_score, np.zeros(len(times), dtype=bool)
        else:
            raise ValueError("历史记录缺少判定有效性，无法正式评价")
        raw = mask(times, data["alarms"]) if data.get("replay") else flags("alarm")
        gap = mask(times, regions.get("communication_gap", []))
        valid = ready & ~missing & ~gap
        if common is not None:
            valid &= mask(times, common)
        anomaly = mask(times, regions.get("anomaly", []))
        normal = np.full(len(times), bool(data["labels_complete"]), dtype=bool)
        normal |= mask(times, regions.get("normal", []))
        normal &= valid & ~anomaly & ~mask(times, regions.get("rare_event", []))
        scored += int((valid & has_score).sum())
        valid_count += int(valid.sum())
        normal_count += int(normal.sum())
        for key, bits in (
            ("valid", valid),
            ("alarm", raw),
            ("gap", gap),
            ("missing", missing & ~gap),
            ("warmup", ~ready & ~missing & ~gap),
            ("normal", normal),
            ("unknown", valid & ~anomaly & ~normal),
            ("judged", normal | (valid & anomaly)),
            ("hit", valid & anomaly & raw),
            ("uncovered", valid & anomaly & ~raw),
        ):
            pieces[key].append(times, bits)
        for e in events.values():
            for s in _slices(times, e["spans"]):
                e["valid"] += int(valid[s].sum())
                e["covered"] += int((valid[s] & raw[s]).sum())
    spans = {k: v.items for k, v in pieces.items()}
    # Use device boundaries (including skipped scores) when available.
    source = data.get("alarms")
    alarms = []
    for i, (a, b) in enumerate(spans["alarm"] if source is None else source):
        alarms.append(dict(alarm_id=f"{name}:A{i + 1}", span=[str(a), str(b)], status="excluded"))
    hits = [(int(a), int(b)) for a, b in spans["hit"]]
    normal = [(int(a), int(b)) for a, b in spans["normal"]]
    from bisect import bisect_right

    def overlaps(seq, a, b):
        j = bisect_right(seq, (b, float("inf")))
        return j and seq[j - 1][1] >= a

    for alarm in alarms:
        a, b = map(int, alarm["span"])
        if overlaps(hits, a, b):
            for e in events.values():
                if any(overlaps(hits, max(a, l), min(b, r)) for l, r in e["spans"] if a <= r and b >= l):
                    e["alarm_ids"].append(alarm["alarm_id"])
                    alarm["status"] = "correct"
        elif overlaps(normal, a, b):
            alarm["status"] = "false"
        if alarm["status"] == "excluded":
            alarm["reason"] = "无已知正常或异常判定点"
    for e in events.values():
        e["spans"] = [[str(a), str(b)] for a, b in e["spans"]]
        e["status"] = "hit" if e["alarm_ids"] else "miss" if e["valid"] else "excluded"
        if not e["valid"]:
            e["reason"] = "无可评价异常采样点"
    excluded = [
        dict(span=s, reason=reason)
        for k, reason in (
            ("gap", "通信中断"),
            ("missing", "缺测"),
            ("warmup", "未就绪"),
            ("unknown", "未知或稀有事件"),
        )
        for s in spans[k]
    ]
    result = dict(
        rows=rows,
        scored=scored,
        valid_count=valid_count,
        normal_scored=normal_count,
        scope=dict(valid=spans["valid"], judged=spans["judged"], normal=spans["normal"], excluded=excluded),
        events=list(events.values()),
        alarms=alarms,
        truncated=False,
        intervals={k: spans[k] for k in ("hit", "uncovered", "unknown")},
    )
    return summarize(result)


def summarize(c):
    for label, key in [("false", "false"), ("correct", "correct"), ("excluded", "unverified")]:
        c["intervals"][key] = [a["span"] for a in c["alarms"] if a["status"] == label]
    c["counts"] = {k: len(v) for k, v in c["intervals"].items()}
    c["metrics"] = metrics({"channel": c})
    return c
