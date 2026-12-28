"""Stable per-run evaluations, bounded window reads and paired comparisons."""

import asyncio
import json
from collections import defaultdict

from fastapi import HTTPException

from .runner import Window, batches
from .standard import SCHEME, evaluate, metrics, summarize


def read_events(folder):
    result = defaultdict(list)
    path = folder / "events.jsonl"
    if path.is_file():
        with path.open() as f:
            for line in f:
                e = json.loads(line)
                if e["kind"] == "closed":
                    result[e["channel"]].append((int(e["start_ns"]), int(e["end_ns"])))
    return result


def compute(folder, run, index, complete, *, window=None, saved=None, common=None, replay=None):
    scheme = run.get("evaluator", SCHEME)
    if scheme != SCHEME:
        raise ValueError("原评估器版本不可用")
    raw = read_events(folder) if not saved else {}
    channels = {}
    for name in run["channels"]:
        if window and name not in window.channels or common is not None and name not in common:
            continue
        l = max(int(run["start_ns"]), int(run.get("starts", {}).get(name, run["start_ns"])))
        r = int(run["end_ns"])
        if window:
            l, r = max(l, window.start_ns), min(r, window.end_ns)
        if l >= r:
            continue
        selected = Window(channels=[name], start_ns=l, end_ns=r)
        labels = []
        incomplete = set()
        for event in index["events"]:
            for span in event["spans"]:
                a, b = max(l, int(span["start_time"])), min(r - 1, int(span["end_time"]))
                if span["channel_id"] in (name, None) and (
                    int(span["start_time"]) < l or int(span["end_time"]) >= r
                ):
                    incomplete.add(event["event_id"])
                if span["channel_id"] in (name, None) and a <= b:
                    labels.append((event["event_id"], event["category"], a, b))
        alarms = None
        if name in raw:
            alarms = [(max(l, a), min(b, r - 1)) for a, b in raw[name] if a < r and b >= l]
        if replay is not None:
            alarms = [(max(l, a), min(b, r - 1)) for a, b in replay if a < r and b >= l]
        data = dict(
            replay=replay is not None,
            channel=name,
            samples=batches(folder / (name + ".parquet"), selected),
            labels=labels,
            labels_complete=complete,
            alarms=alarms,
            legacy_mad=run.get("detector") == "startup-mad/v1",
            common=common.get(name) if common is not None else None,
        )
        c = evaluate(data, scheme["params"])
        for event in c["events"]:
            event["complete"] = (
                event["event_id"] not in incomplete
                and bool(event["valid"])
                and all(
                    any(int(a) <= int(x) and int(b) >= int(y) for a, b in c["scope"]["valid"])
                    for x, y in event["spans"]
                )
            )
        if saved:
            # Local sample counts change with the viewport. Decisions never do.
            original = saved["channels"][name]
            by_id = {e["label_id"]: e for e in original["events"]}
            for e in c["events"]:
                local = {k: e[k] for k in ("spans", "valid", "covered")}
                original_id = e["label_id"]
                e.clear()
                e.update(by_id[original_id])
                e.update(local)
            c["alarms"] = [
                a for a in original["alarms"] if int(a["span"][0]) < r and int(a["span"][1]) >= l
            ]
            summarize(c)
        channels[name] = c
    return dict(
        run_id=run["id"],
        evaluator=scheme,
        labels_complete=complete,
        channels=channels,
        metrics=metrics(channels),
        interval_limit=None,
    )


def saved_report(folder):
    path = folder / "evaluation-v1.json"
    if path.exists():
        return json.loads(path.read_text())
    return None


async def assess(lib, pid, folder, run, index, complete, retry=False):
    key = run["id"]
    async with lib.assess_lock:
        prior = await asyncio.to_thread(saved_report, folder)
        if prior:
            return prior

        def mark(state, reason=None):
            lib.db.execute(
                "INSERT OR REPLACE INTO offline_evaluations VALUES(?,?,?,?)", (key, pid, state, reason)
            )

        state = lib.db.execute("SELECT state,error FROM offline_evaluations WHERE run=?", (key,)).fetchone()
        if state and state[0] == "failed" and not retry:
            raise HTTPException(409, state[1])
        mark("running")

        def write():
            report = compute(folder, run, index, complete)
            report["origin"] = "automatic" if "evaluator" in run else "historical"
            tmp = folder / ".evaluation-v1.tmp"
            tmp.write_text(json.dumps(report, ensure_ascii=False, allow_nan=False))
            tmp.replace(folder / "evaluation-v1.json")
            return report

        try:
            report = await asyncio.to_thread(write)
        except Exception as exc:
            reason = "评估失败 · " + str(exc)[:220]
            mark("failed", reason)
            raise HTTPException(409, reason) from exc
        mark("completed")
        return report


def intersection(a, b):
    i = j = 0
    out = []
    while i < len(a) and j < len(b):
        x, y = map(int, a[i])
        u, v = map(int, b[j])
        if max(x, u) <= min(y, v):
            out.append((max(x, u), min(y, v)))
        if y <= v:
            i += 1
        else:
            j += 1
    return out


def compare(root, runs, reports, index, complete):
    first, second = reports
    if first["evaluator"] != second["evaluator"]:
        raise HTTPException(409, "评估方案不一致")
    common = {}
    for n, c in first["channels"].items():
        if n in second["channels"]:
            other = second["channels"][n]["scope"]
            spans = intersection(c["scope"].get("judged", []), other.get("judged", []))
            if spans:
                common[n] = spans
    if not common:
        raise HTTPException(409, "没有共同有效范围，不能直接比较")
    values = []
    for run, report in zip(runs, reports):
        subset = compute(root / run["id"], run, index, complete, common=common)
        values.append(
            dict(
                run_id=run["id"],
                metrics=subset["metrics"],
                excluded=sum(c["valid_count"] for c in report["channels"].values())
                - sum(c["valid_count"] for c in subset["channels"].values()),
                channels={
                    n: dict(
                        metrics=c["metrics"],
                        samples=c["valid_count"],
                        events={e["event_id"]: e["status"] for e in c["events"] if e["valid"]},
                        false=c["intervals"]["false"],
                    )
                    for n, c in subset["channels"].items()
                },
            )
        )
    return dict(
        results=values, common={n: [[str(a), str(b)] for a, b in spans] for n, spans in common.items()}
    )
