"""Validate a private dataset snapshot and build its read-only channel/event index."""

import json
import shutil
from collections import Counter, defaultdict
from hashlib import file_digest, sha256
from pathlib import Path
from typing import Literal
from zipfile import ZipFile

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

TYPES = {
    key: pa.type_for_alias(key)
    for key in ("float32", "float64", "int32", "int64", "uint32", "uint64", "boolean")
}
BASE = {"metadata.json", "channels.json"}
LABELS = {"labels.parquet", "anomaly_types.json"}


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True, allow_inf_nan=False)


class Metadata(Record):
    name: str = Field(min_length=1, max_length=160)
    version: str = Field(min_length=1, max_length=80)
    description: str = ""
    start_time: str = Field(pattern=r"^-?\d{1,19}$")
    end_time: str = Field(pattern=r"^-?\d{1,19}$")
    labels_complete: bool | None = None


class Channel(Record):
    channel_id: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$")
    name: str = ""
    description: str = ""
    subsystem: str = ""
    group: str = ""
    unit: str | None = None
    data_type: str
    semantic_type: Literal[
        "continuous", "discrete", "boolean", "categorical", "counter", "bitmask", "unknown"
    ]
    sampling_type: Literal["periodic", "irregular", "event_driven", "unknown"] = "unknown"
    sample_rate_hz: float | None = Field(default=None, gt=0)
    attributes: dict = Field(default_factory=dict)


class Event(Record):
    event_id: str = Field(min_length=1)
    category: Literal["anomaly", "rare_event", "normal", "communication_gap"]
    fault_type: str | None = None
    description: str | None = None


def check(ok, message):
    if not ok:
        raise ValueError(message)


def unpack(archive, dst):
    """Accept one dataset at zip root or below one wrapper. Never extract supplied paths."""
    with ZipFile(archive) as z:
        files = [
            i
            for i in z.infolist()
            if not i.is_dir()
            and not i.filename.startswith("__MACOSX/")
            and Path(i.filename).name != ".DS_Store"
        ]
        roots = [
            i.filename.removesuffix("metadata.json")
            for i in files
            if Path(i.filename).name == "metadata.json"
        ]
        check(
            len(roots) == 1
            and all(".." not in Path(i.filename).parts and not i.filename.startswith("/") for i in files),
            "ZIP 必须包含一个 metadata.json",
        )
        check(sum(i.file_size for i in files) <= 32 * 1024**3, "解压超过 32 GiB，请改用服务器目录导入")
        for item in files:
            name = item.filename.removeprefix(roots[0])
            parts = name.split("/")
            check(
                item.filename.startswith(roots[0])
                and "\\" not in name
                and (
                    name in BASE | LABELS
                    or (len(parts) == 2 and parts[0] == "channels" and parts[1].endswith(".parquet"))
                ),
                "压缩包目录结构不符",
            )
            path = dst / name
            path.parent.mkdir(exist_ok=True)
            with z.open(item) as src, path.open("xb") as out:
                shutil.copyfileobj(src, out, 1024**2)


def snapshot(source, dst):
    check(source.is_dir() and not source.is_symlink(), "暂存目录无效")
    for path in source.rglob("*"):
        check(not path.is_symlink(), "不支持符号链接")
        if path.name == ".DS_Store":
            continue
        rel = path.relative_to(source)
        if rel.as_posix() == "channels" and path.is_dir():
            (dst / rel).mkdir()
            continue
        check(
            path.is_file()
            and (
                rel.as_posix() in BASE | LABELS
                or (rel.parent == Path("channels") and path.suffix == ".parquet")
            ),
            f"意外文件 {rel}",
        )
        shutil.copyfile(path, dst / rel)


def channel_index(path, channel):
    key = channel.channel_id
    file = pq.ParquetFile(path)
    schema = file.schema_arrow
    check(
        schema.names == ["timestamp", "value"]
        and schema[0].type == pa.int64()
        and channel.data_type in TYPES
        and schema[1].type == TYPES[channel.data_type],
        f"{key} 的 timestamp / value 列或存储类型不符",
    )
    first = last = None
    valid = 0
    distribution = Counter()
    track = channel.semantic_type in {"boolean", "categorical", "discrete", "bitmask"}
    previous, transitions = None, 0
    low = high = None
    mean = m2 = 0.0
    for batch in file.iter_batches(batch_size=262144):
        ts, data = batch.columns
        check(not ts.null_count, f"{key} 时间戳为空")
        t = ts.to_numpy()
        check(
            not ts.null_count and (last is None or last < int(t[0])) and (t[1:] > t[:-1]).all(),
            f"{key} 时间戳重复、乱序或为空",
        )
        if first is None:
            first = int(t[0])
        last = int(t[-1])
        vals = data.drop_null().to_numpy(zero_copy_only=False)
        if not len(vals):
            continue
        check(np.isfinite(vals).all(), f"{key} 含非有限值，请用 null 表示缺失")
        if track:
            transitions += int(np.count_nonzero(vals[1:] != vals[:-1]))
            transitions += int(previous is not None and previous != vals[0])
            previous = vals[-1].item()
            if distribution is not None:
                states, counts = np.unique(vals, return_counts=True)
                if len(states) > 128:
                    distribution = None
                else:
                    distribution.update(dict(zip(map(str, states), map(int, counts))))
                    if len(distribution) > 128:
                        distribution = None
        a, b = vals.min().item(), vals.max().item()
        low, high = (a, b) if not valid else (min(low, a), max(high, b))
        delta = float(vals.mean(dtype=float)) - mean
        n = len(vals)
        mean += delta * n / (valid + n)
        m2 += float(vals.var(dtype=float)) * n + delta**2 * valid * n / (valid + n)
        valid += n
    check(first is not None, f"{key} 无采样记录")
    return dict(
        **channel.model_dump(),
        rows=file.metadata.num_rows,
        size=path.stat().st_size,
        start_time=str(first),
        end_time=str(last),
        missing=file.metadata.num_rows - valid,
        minimum=str(low) if valid else None,
        maximum=str(high) if valid else None,
        transitions=transitions if track else None,
        distribution=distribution if track else None,
        mean=mean if valid else None,
        std=(m2 / valid) ** 0.5 if valid else None,
    )


def index_events(folder, channels, meta):
    raw = json.loads((folder / "anomaly_types.json").read_text("utf-8"))
    entries = TypeAdapter(list[Event]).validate_python(raw["events"])
    events = {e.event_id: dict(**e.model_dump(), spans=[]) for e in entries}
    check(len(entries) == len(events), "事件编号重复")
    labels = pq.ParquetFile(folder / "labels.parquet")
    schema = labels.schema_arrow
    check(
        schema.names == ["event_id", "channel_id", "start_time", "end_time"]
        and all(f.type in (pa.string(), pa.large_string()) for f in list(schema)[:2])
        and schema[2].type == schema[3].type == pa.int64(),
        "labels.parquet 列名或类型不符",
    )
    seen = set()
    for batch in labels.iter_batches():
        for eid, channel, start, end in zip(*(col.to_pylist() for col in batch.columns)):
            check(eid in events, f"缺少事件定义 {eid}")
            e = events[eid]
            check(
                channel in channels or (channel is None and e["category"] == "communication_gap"),
                f"{eid} 引用无效通道 {channel}",
            )
            check(
                start is not None
                and end is not None
                and int(meta.start_time) <= start <= end <= int(meta.end_time),
                f"{eid} 标注越界或起止顺序错误",
            )
            key = (eid, channel, start, end)
            check(key not in seen, f"{eid} 重复的标注行")
            seen.add(key)
            e["spans"].append(dict(channel_id=channel, start_time=str(start), end_time=str(end)))
    check(all(e["spans"] for e in events.values()), "存在没有时间标注的事件")
    # Normal and anomaly truth for a channel cannot cover the same sample time.
    by_channel = defaultdict(list)
    for event in events.values():
        category = event["category"]
        if category in {"normal", "anomaly"}:
            for span in event["spans"]:
                by_channel[span["channel_id"]].append(
                    (int(span["start_time"]), int(span["end_time"]), category)
                )
    for channel, ranges in by_channel.items():
        ends = {}
        for start, end, category in sorted(ranges):
            other = "normal" if category == "anomaly" else "anomaly"
            check(ends.get(other, start - 1) < start, f"{channel} 的正常区间与异常区间重叠")
            ends[category] = max(end, ends.get(category, end))
    return list(events.values())


def validate(folder):
    meta = Metadata.model_validate_json((folder / "metadata.json").read_bytes())
    raw = json.loads((folder / "channels.json").read_text("utf-8"))
    items = TypeAdapter(list[Channel]).validate_python(raw["channels"])
    names = {c.channel_id for c in items}
    check(items and len(items) == len({key.casefold() for key in names}), "通道为空或通道编号重复")
    files = {p.name for p in (folder / "channels").iterdir()}
    check(files == {key + ".parquet" for key in names}, "通道清单与波形文件不一致")
    n = sum((folder / name).exists() for name in LABELS)
    check(
        (n == 2 and meta.labels_complete is not None)
        or (not n and "labels_complete" not in meta.model_fields_set),
        "标注文件必须成对提供并声明 labels_complete，无标注时省略此字段",
    )
    events = index_events(folder, names, meta) if n else []
    channels = [channel_index(folder / "channels" / (c.channel_id + ".parquet"), c) for c in items]
    check(
        min(int(c["start_time"]) for c in channels) == int(meta.start_time)
        and max(int(c["end_time"]) for c in channels) == int(meta.end_time),
        "数据集起止时间与采样记录不一致",
    )
    digest = sha256()
    size = 0
    for path in sorted(folder.rglob("*")):
        if path.is_file():
            size += path.stat().st_size
            with path.open("rb") as stream:
                digest.update(file_digest(stream, "sha256").digest())
            digest.update(path.relative_to(folder).as_posix().encode())
    info = dict(
        **meta.model_dump(exclude_none=True),
        size=size,
        dataset_digest=digest.hexdigest(),
        channel_count=len(items),
        rows=sum(c["rows"] for c in channels),
        categories=dict(Counter(e["category"] for e in events)),
        event_count=len(events),
        span_count=sum(len(e["spans"]) for e in events),
    )
    return info, dict(channels=channels, events=events)
