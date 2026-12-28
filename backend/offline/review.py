"""Read-only offline diagnostics. Time bounds in the response are inclusive nanoseconds."""

from collections import defaultdict

import numpy as np
import pyarrow.parquet as pq

from .runner import batches


def _merge(spans):
    merged = []
    for a, b in sorted(spans):
        if merged and a <= merged[-1][1] + 1:
            merged[-1][1] = max(b, merged[-1][1])
        else:
            merged.append([a, b])
    return merged


def _slices(times, spans):
    for a, b in spans:
        if b < times[0]:
            continue
        if a > times[-1]:
            break
        yield slice(times.searchsorted(a), times.searchsorted(b, side="right"))


class Segments:
    """Coalesce consecutive samples across Parquet batch boundaries."""

    def __init__(self, limit):
        self.items = []
        self.count = 0
        self.limit = limit
        self.continues = False

    def append(self, times, mask):
        changes = np.flatnonzero(np.diff(mask, prepend=False, append=False)).reshape(-1, 2)
        if self.continues and mask[0]:
            if self.count <= self.limit:
                self.items[-1][1] = str(times[changes[0, 1] - 1])
            changes = changes[1:]
        self.continues = bool(mask[-1])
        for left, right in changes[:max(0, self.limit - self.count)]:
            self.items.append([str(times[left]), str(times[right - 1])])
        self.count += len(changes)


def _channel(path, labels, complete, limit, *, window=None):
    """Count coverage on full-resolution scored samples, never on chart extrema."""
    events = {}
    regions = defaultdict(list)
    for event, span in labels:
        pair = int(span["start_time"]), int(span["end_time"])
        category = event["category"]
        if category == "anomaly":
            item = events.setdefault(event["event_id"], {"spans": [], "valid": 0, "covered": 0})
            item["spans"].append(pair)
        regions[category].append(pair)
    for item in events.values():
        item["spans"] = _merge(item["spans"])
    regions = {k: _merge(v) for k, v in regions.items()}
    parts = {k: Segments(limit) for k in ("hit", "false", "unknown", "uncovered")}
    scored = normal_scored = 0
    stream = batches(path, window) if window else pq.ParquetFile(path).iter_batches(
        columns=["timestamp", "score", "alarm"], batch_size=131072
    )
    for batch in stream:
        if not len(batch):
            continue
        t = batch.column(0).to_numpy()
        valid = batch.column(1).is_valid().to_numpy(zero_copy_only=False)
        alarm = batch.column(2).fill_null(False).to_numpy(zero_copy_only=False) & valid
        scored += int(valid.sum())
        normal = np.full(len(t), complete, dtype=bool)
        anomaly = np.zeros(len(t), dtype=bool)
        for s in _slices(t, regions.get("normal", [])):
            normal[s] = True
        for kind in ("rare_event", "communication_gap"):
            for s in _slices(t, regions.get(kind, [])):
                normal[s] = False
                if kind == "communication_gap":
                    valid[s] = False
        for item in events.values():
            for s in _slices(t, item["spans"]):
                anomaly[s] = True
                item["valid"] += int(valid[s].sum())
                item["covered"] += int((alarm[s] & valid[s]).sum())
        parts["uncovered"].append(t, ~alarm & anomaly & valid)
        parts["hit"].append(t, alarm & anomaly & valid)
        normal_scored += int((normal & ~anomaly & valid).sum())
        parts["false"].append(t, alarm & ~anomaly & normal)
        parts["unknown"].append(t, alarm & ~(anomaly & valid) & ~normal)
    results = []
    for key, item in events.items():
        segments = [[str(a), str(b)] for a, b in item.pop("spans")]
        results.append(dict(event_id=key, spans=segments, **item))
    return dict(
        scored=scored,
        normal_scored=normal_scored,
        events=results,
        intervals={k: v.items for k, v in parts.items()},
        counts={k: v.count for k, v in parts.items()},
        truncated=any(v.count > len(v.items) for v in parts.values()),
    )


def review(folder, run, index, complete, *, window=None):
    channels = run["channels"]
    labels = defaultdict(list)
    for event in index["events"]:
        for span in event["spans"]:
            labels[span["channel_id"]].append((event, span))
    result = {}
    # Bound the size of detailed intervals even on noisy multi-year recordings.
    limit = max(100, 60000 // max(1, len(channels)))
    for name in channels:
        start = int(run.get("starts", {}).get(name, run["start_ns"]))
        end = min(int(run["end_ns"]), int(run.get("ends", {}).get(name, run["end_ns"])) + 1)
        if window:
            start, end = max(start, window.start_ns), min(end, window.end_ns)
            if start >= end:
                continue
        selected = []
        for event, span in labels[name] + labels[None]:
            a, b = max(start, int(span["start_time"])), min(end - 1, int(span["end_time"]))
            if a <= b:
                selected.append((event, dict(start_time=a, end_time=b)))
        result[name] = _channel(folder / (name + ".parquet"), selected, complete, limit, window=window)
    return {"run_id": run["id"], "channels": result, "interval_limit": limit}
