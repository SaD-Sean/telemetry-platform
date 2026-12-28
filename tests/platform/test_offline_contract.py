"""Integration fixtures for a plain alarm-only service and a fixed dataset."""

import asyncio
import hashlib
import json
import struct

import pyarrow as pa
import pyarrow.parquet as pq
from test_offline import BASE, HEADERS, sample
from test_offline_remote import unpack
from test_projects import request
from websockets.asyncio.server import serve

from backend.api.projects import create_workspace_app
from backend.evaluation.worker import Experiments
from backend.offline import official


async def alarm_only(ws):
    cmd = json.loads(await ws.recv())

    async def send(kind, **kw):
        await ws.send(json.dumps(dict(type=kind, stream_id=cmd["stream_id"], **kw)))

    op = cmd["type"]
    identity = dict(protocol=1, algorithm_id="limit", system_version="1")
    if op == "capabilities":
        return await send(
            op,
            **identity,
            encoding="ns-le-v1",
            max_batch=8192,
            max_channels=10,
            data_types=["float32"],
            operations=["start", "validate_config"],
        )
    if op == "get_configuration":
        return await send(
            "configuration",
            **identity,
            format="json",
            content="{}",
            sha256=hashlib.sha256(b"{}").hexdigest(),
            parameters=[],
        )
    cfg = cmd["configuration"]
    if op == "validate_config":
        if json.loads(cfg["content"]).get("limit", 10) > 100:
            return await send("error", code="invalid", message="limit")
        return await send("validated", config_sha256=cfg["sha256"])
    assert op == "start" and cfg["id"]
    await send("ready", protocol=1, max_batch=8192, config_sha256=cfg["sha256"])
    header, data = unpack(await ws.recv())
    assert header.pop("type") == "data"
    ts = [t for t, _, _ in struct.iter_unpack("<qBf", data)]
    assert len(ts) == 6
    header["received"] = 6

    def event(k, i):
        return dict(
            kind=k,
            channel="x",
            config_version=cfg["version"],
            start_ns=str(ts[i]),
            end_ns=None if k == "opened" else str(ts[i]),
        )

    await send(
        "events",
        items=[event("opened", 3), event("closed", 3), event("opened", 5)],
        **{k: v for k, v in header.items() if k != "stream_id"},
    )
    head = json.dumps(dict(type="result", event_count=3, **header)).encode()
    out = b"".join(struct.pack("<qdB", t, float("nan"), flag) for t, flag in zip(ts, [0, 1, 4, 3, 1, 3]))
    await ws.send(struct.pack("<I", len(head)) + head + out)
    assert json.loads(await ws.recv())["type"] == "finish"
    await send(
        "completed",
        input_complete=True,
        status="completed",
        config_sha256=cfg["sha256"],
        config_version=cfg["version"],
        events=[event("closed", 5)],
        init_ms=0,
        compute_ms=2,
        resources={"peak_memory_bytes": 123, "unknown": "ignore"},
        channels={"x": dict(samples=6, missing=1, scored=0, alarms=2)},
    )


def test_two_devices_no_score_and_retry(tmp_path, monkeypatch):
    ds = sample(tmp_path / "inbox" / "v1")
    monkeypatch.setenv("DATASET_INBOX", str(ds.parent))
    pq.write_table(
        pa.table(
            dict(
                timestamp=range(BASE, BASE + 30),
                value=pa.array([8, 9, None, 12, 9, 11] + [1] * 24, type=pa.float32()),
            )
        ),
        ds / "channels/x.parquet",
    )
    ids = ["L0", "L1", "L2"]
    times = [BASE, BASE + 3, BASE + 4]
    pq.write_table(
        pa.table(dict(event_id=ids, channel_id=["x"] * 3, start_time=times, end_time=times)),
        ds / "labels.parquet",
    )
    (ds / "anomaly_types.json").write_text(
        json.dumps({"events": [dict(event_id=k, category="anomaly") for k in ids]})
    )

    async def run():
        async with serve(alarm_only, "127.0.0.1", 0) as first, serve(alarm_only, "127.0.0.1", 0) as second:
            monkeypatch.setenv(
                "DETECTOR_AGENT_ENDPOINTS",
                json.dumps(
                    {
                        k: {"url": f"ws://127.0.0.1:{s.sockets[0].getsockname()[1]}/v1/stream"}
                        for k, s in [("one", first), ("two", second)]
                    }
                ),
            )
            app = create_workspace_app(Experiments(tmp_path / "db", "http://esa.example"))
            async with app.router.lifespan_context(app):

                async def post(path, body, code=200):
                    status, reply = await request(app, path, "POST", body)
                    assert status == code, reply
                    return reply

                async def get(path):
                    code, reply = await request(app, path)
                    assert code == 200, reply
                    return reply

                _, info = await request(app, "/api/datasets?directory=v1", "POST", headers=HEADERS)
                pid = (
                    await post(
                        "/api/projects",
                        dict(mode="offline", name="research", dataset_version_id=info["id"]),
                        201,
                    )
                )["id"]
                base = f"/projects/{pid}/api/offline"
                devices = [
                    (
                        await post(
                            "/api/detector-devices/" + k + "/algorithms",
                            dict(name="limit", algorithm="limit", version="1"),
                            201,
                        )
                    )["id"]
                    for k in ("one", "two")
                ]
                one, two = devices
                caps = await post(f"/api/detection-systems/{one}/offline-capabilities", {}, 200)
                assert caps["batch"] and caps["max_channels"] == 10
                a = await post(base + "/versions", dict(system_id=one, channels=["x"]), 201)
                b = await post(base + "/versions", dict(system_id=two, parent=a["id"]), 201)
                assert (
                    a["id"] != b["id"] and a["version"] == b["version"] == "V1" and b["parent"] == a["id"]
                )
                await post(base + "/versions", dict(system_id=one, content='{"limit":101}'), 422)
                win = dict(channels=["x"], start_ns=str(BASE), end_ns=str(BASE + 6))
                await post(base + "/runs", dict(**win, system_id=two, config_id=a["id"]), 409)
                expected = dict(hit=1, miss=1, correct=1, false=1, precision=0.5, recall=0.5, f1=0.5)
                paths = []
                for i, cfg in enumerate((a, b)):
                    original = official.compute
                    if i:

                        def failure(*args, **kwargs):
                            raise ValueError("test retry")

                        monkeypatch.setattr(official, "compute", failure)
                    rid = (
                        await post(
                            base + "/runs", dict(**win, system_id=devices[i], config_id=cfg["id"]), 202
                        )
                    )["id"]
                    uri = base + "/runs/" + rid
                    paths.append(uri)
                    for _ in range(300):
                        row = (await get(base + "/runs"))["runs"][0]
                        if row["state"] != "running" and row["evaluation_state"] not in (None, "running"):
                            break
                        await asyncio.sleep(0.01)
                    assert row["resources"] == {"peak_memory_bytes": 123}
                    assert row["state"] == "completed" and row["scored"] == 0, row
                    assert row["device"] == ("one", "two")[i]
                    if i:
                        assert row["evaluation_state"] == "failed"
                        monkeypatch.setattr(official, "compute", original)
                        assert (await post(uri + "/evaluate", {}))["metrics"] == expected
                    report = await get(uri + "/review")
                    assert report["metrics"] == expected
                    assert report["channels"]["x"]["valid_count"] == 4
                    assert (await post(base + "/wave?run_id=" + rid, win))["threshold"] is None
                assert len((await get(base + "/runs"))["runs"]) == 2
                compare = await get(paths[0] + "/compare/" + rid)
                assert [r["metrics"] for r in compare["results"]] == [expected, expected]

    asyncio.run(run())


def test_window_keeps_original_hit_and_alarm_identity(tmp_path):
    pq.write_table(
        pa.table(
            dict(
                timestamp=range(6),
                score=[0.0] * 6,
                alarm=[False, True, True, False, False, False],
                ready=[True] * 6,
                missing=[False] * 6,
            )
        ),
        tmp_path / "x.parquet",
    )
    index = dict(
        events=[
            dict(
                event_id="A",
                category="anomaly",
                spans=[
                    dict(channel_id="x", start_time="2", end_time="2"),
                    dict(channel_id="x", start_time="4", end_time="4"),
                ],
            )
        ]
    )
    run = dict(id="test", channels=["x"], start_ns=0, end_ns=6)
    report = official.compute(tmp_path, run, index, True)
    assert report["metrics"]["false"] == 0
    assert report["metrics"]["hit"] == 1
    w = official.Window(channels=["x"], start_ns=4, end_ns=5)
    local = official.compute(tmp_path, run, index, True, window=w, saved=report)
    assert local["channels"]["x"]["events"][0]["status"] == "hit"
    assert local["metrics"]["miss"] == 0
    unknown = official.compute(tmp_path, run, dict(events=[]), None)
    assert unknown["metrics"]["false"] == 0 and unknown["metrics"]["f1"] is None
