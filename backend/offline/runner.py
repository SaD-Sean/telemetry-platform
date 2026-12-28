"""Bounded Parquet reads. Shared by local and remote offline detection."""

from threading import Event
from time import monotonic

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
from pydantic import BaseModel, ConfigDict, Field

from .dataset import check


class Window(BaseModel):
    model_config = ConfigDict(extra="forbid")
    channels: list[str] = Field(min_length=1)
    start_ns: int
    end_ns: int

    def validate_range(self, info, index):
        check(
            int(info["start_time"]) <= self.start_ns < self.end_ns <= int(info["end_time"]) + 1,
            "请选择数据集内的有效时间范围",
        )
        names = {c["channel_id"] for c in index["channels"]}
        check(
            len(self.channels) == len(set(self.channels)) and set(self.channels) <= names, "通道重复或不存在"
        )


def batches(path, window):
    f = pq.ParquetFile(path)
    groups = []
    for i in range(f.num_row_groups):
        stats = f.metadata.row_group(i).column(0).statistics
        if not stats or not stats.has_min_max or stats.min < window.end_ns and stats.max >= window.start_ns:
            groups.append(i)
    for b in f.iter_batches(row_groups=groups, batch_size=131072):
        times = b.column(0).to_numpy()
        left = times.searchsorted(window.start_ns)
        right = len(times) if window.end_ns >= 2**63 else times.searchsorted(window.end_ns)
        if right > left:
            yield b.slice(int(left), int(right - left))


def count_rows(path, window):
    # Trust an entire row group only if both temporal bounds fit.
    file = pq.ParquetFile(path)
    count = 0
    for i in range(file.num_row_groups):
        group = file.metadata.row_group(i)
        stats = group.column(0).statistics
        if stats and stats.has_min_max:
            if stats.max < window.start_ns or stats.min >= window.end_ns:
                continue
            if window.start_ns <= stats.min and stats.max < window.end_ns:
                count += group.num_rows
                continue
        for block in file.iter_batches(row_groups=[i], columns=["timestamp"]):
            timestamps = block.column(0).to_numpy()
            end = len(timestamps) if window.end_ns >= 2**63 else timestamps.searchsorted(window.end_ns)
            count += int(end - timestamps.searchsorted(window.start_ns))
    return count


def estimate(folder, window, index, windows=None):
    rows, size = {}, 0
    for c in index["channels"]:
        name = c["channel_id"]
        if name in window.channels:
            n = count_rows(folder / "channels" / (name + ".parquet"), windows[name] if windows else window)
            rows[name] = n
            size += round(c["size"] * n / c["rows"])
    counts = sum(
        e["category"] == "anomaly"
        and any(
            s["channel_id"] in rows
            and int(s["start_time"]) < window.end_ns
            and int(s["end_time"]) >= (windows[s["channel_id"]].start_ns if windows else window.start_ns)
            for s in e["spans"]
        )
        for e in index["events"]
    )
    return dict(counts=rows, rows=sum(rows.values()), size=size, anomalies=counts)


def series(path, window, limit=1600):
    # Bucket extrema by sample order and retain timestamps. Keep only bounded output.
    n = count_rows(path, window)
    step = 1 if n <= limit else (n + limit // 4 - 1) // (limit // 4)
    points = []
    for b in batches(path, window):
        t = b.column(0).to_numpy()
        value = b.column(1)
        values = value.to_numpy(zero_copy_only=False)
        for i in range(0, len(t), step):
            part = values[i : i + step]
            indices = {i, i + len(part) - 1}
            if len(part) > 2:
                if not np.isnan(part).all():
                    indices.update((i + int(np.nanargmin(part)), i + int(np.nanargmax(part))))
                if np.isnan(part).any():
                    indices.add(i + int(np.argmax(np.isnan(part))))
            if b.num_columns >= 3 and step > 1:
                alarms = b.column(2).slice(i, len(part)).fill_null(False).to_numpy(zero_copy_only=False)
                if alarms.any():
                    indices.add(i + int(alarms.argmax()))
            for j in sorted(indices):
                v = value[j].as_py()
                if isinstance(v, int) and abs(v) > 2**53 - 1:
                    v = str(v)
                points.append([str(t[j]), v] + ([b.column(2)[j].as_py()] if b.num_columns >= 3 else []))
    return dict(points=points, rows=n, reduced=step > 1)


class LocalJob:
    """Fit once on the first twenty records per channel and carry alarm state across batches."""

    def __init__(self):
        self.stop = Event()
        self.progress = dict(processed=0, alerts=0, elapsed=0, input_bytes=0)

    def execute(self, folder, output, window):
        started = monotonic()
        output.mkdir()
        self.progress["total"] = sum(
            count_rows(folder / "channels" / (name + ".parquet"), window) for name in window.channels
        )
        thresholds = {}
        for name in window.channels:
            source = folder / "channels" / (name + ".parquet")
            if self.stop.is_set():
                return {}
            warm = []
            for b in batches(source, window):
                warm.extend(b.column(1).slice(0, 20 - len(warm)).to_pylist())
                if len(warm) == 20:
                    break
            valid = [v for v in warm if v is not None]
            check(
                all(not isinstance(v, int) or abs(v) < 2**53 for v in valid),
                f"{name} 整数超出本地浮点检测精度",
            )
            check(len(warm) == 20 and valid, f"{name} 无法完成前 20 点校准")
            center = float(np.median(valid))
            threshold = 8 * 1.4826 * float(np.median(np.abs(np.array(valid, dtype=float) - center)))
            thresholds[name] = dict(center=center, threshold=threshold)
            count, active = 0, False
            from .protocol import SCHEMA as schema
            with pq.ParquetWriter(output / (name + ".parquet"), schema, compression="zstd") as writer:
                for b in batches(source, window):
                    if self.stop.is_set():
                        return {}
                    values = b.column(1).to_numpy(zero_copy_only=False)
                    if pa.types.is_integer(b.column(1).type) and b.column(1).type.bit_width == 64:
                        exact = b.column(1).drop_null().to_numpy()
                        check(
                            not len(exact) or (int(exact.max()) < 2**53 and int(exact.min()) > -(2**53)),
                            f"{name} 整数超出本地浮点检测精度",
                        )
                    scores = np.abs(values.astype(float) - center)
                    scores[: max(0, 20 - count)] = np.nan
                    alarms = scores > threshold
                    starts = int(alarms[0] and not active) + int(np.count_nonzero(alarms[1:] & ~alarms[:-1]))
                    active = bool(alarms[-1])
                    writer.write_table(
                        pa.Table.from_arrays(
                            [b.column(0), pa.array(scores, from_pandas=True), pa.array(alarms),
                             pa.array(np.isfinite(scores)), b.column(1).is_null()], schema=schema
                        )
                    )
                    count += len(b)
                    self.progress.update(
                        input_bytes=self.progress["input_bytes"]+len(b)*(9+max(1,b.column(1).type.bit_width//8)),
                        processed=self.progress["processed"] + len(b),
                        alerts=self.progress["alerts"] + starts,
                        elapsed=monotonic() - started,
                    )
            check(count > 20, f"{name} 至少需要 21 个采样点")
        self.progress.update(init_ms=0,compute_ms=(monotonic()-started)*1000)
        return thresholds
