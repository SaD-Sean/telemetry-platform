"""Run the platform against a small offline v1 WebSocket peer."""

import asyncio
import hashlib
import json
import struct

import pyarrow as pa
import pytest
from test_offline import BASE, HEADERS, sample
from test_projects import request
from websockets.asyncio.server import serve

from backend.api.projects import create_workspace_app
from backend.evaluation.worker import Experiments
from backend.offline.protocol import offline_url, packet
from backend.offline.remote import ResultStore


def unpack(frame):
    (length,) = struct.unpack_from("<I", frame)
    return json.loads(frame[4 : 4 + length]), frame[4 + length :]


def test_typed_records():
    batch = pa.record_batch(
        {"timestamp": [BASE, BASE + 2], "value": pa.array([2**64 - 1, None], type=pa.uint64())}
    )
    _, payload = unpack(packet({}, batch))
    assert list(struct.iter_unpack("<qBQ", payload)) == [(BASE, 1, 2**64 - 1), (BASE + 2, 0, 0)]
    with pytest.raises(ValueError):
        offline_url("ws://host/unregistered-route")


class Device:
    mode = "normal"

    def __init__(self):
        self.waiting = asyncio.Event()

    async def handle(self, ws):
        assert ws.request.path == "/v1/offline"
        cmd = json.loads(await ws.recv())
        op = cmd["type"]

        async def send(kind, **data):
            await ws.send(json.dumps(dict(type=kind, stream_id=cmd["stream_id"], **data)))

        if op == "capabilities":
            return await send(
                "capabilities",
                protocol=1,
                algorithm_id="smed",
                system_version="1",
                encoding="ns-le-v1",
                max_batch=6,
                max_channels=25,
                max_calibration=100000,
                operations=["initialize", "start", "validate_config"],
                data_types=["float32"],
            )
        if op == "validate_config":
            return await send("validated", config_sha256=cmd["configuration"]["sha256"])
        init = op == "initialize"
        assert init or op == "start"
        cfg = cmd.get("configuration", {})
        await send("ready", protocol=1, max_batch=6, config_sha256=cfg.get("sha256"))
        times = []
        async for frame in ws:
            if isinstance(frame, str):
                assert json.loads(frame)["type"] == "finish"
                break
            h, body = unpack(frame)
            rows = list(struct.iter_unpack("<qBf", body))
            assert h.pop("type") == ("calibration_data" if init else "data")
            assert h["batch_id"] == len(times) // 6 and len(rows) == h["count"] <= 6
            times.extend(t for t, _, _ in rows)
            h["received"] = len(times)
            if init:
                await ws.send(json.dumps(dict(type="progress", **h)))
                continue
            if self.mode == "wait":
                self.waiting.set()
                assert json.loads(await ws.recv())["type"] == "cancel"
                return
            if self.mode == "interrupt":
                return await send("cancelled", reason="online_priority")
            head = json.dumps(dict(type="result", event_count=0, **h)).encode()
            out = b"".join(
                struct.pack("<qdB", t + int(self.mode == "shift"), 0.1, 1 if valid else 4)
                for t, valid, _ in rows
            )
            await ws.send(struct.pack("<I", len(head)) + head + out)
        if init:
            assert times == list(range(BASE, BASE + 20))
            version = cmd["config_version"]
            content = json.dumps(
                {
                    "schema_version": 1,
                    "config_version": version,
                    "channels": {"x": {"decision": {"threshold": 0.5}}},
                    "calibration": {"x": {"start_ns": str(times[0]), "end_ns": str(times[-1])}},
                }
            )
            cfg = {
                "version": version,
                "format": "json",
                "content": content,
                "sha256": hashlib.sha256(content.encode()).hexdigest(),
            }
            return await send(
                "configuration", status="ready", configuration=cfg, reports={"x": {"status": "ready"}}
            )
        assert times == list(range(BASE + 20, BASE + 30))
        await send(
            "completed",
            input_complete=True,
            status="completed",
            config_sha256=cfg["sha256"],
            config_version=cfg["version"],
            events=[],
            channels={"x": {"samples": 10, "scored": 9, "missing": 1, "alarms": 0}},
        )


def test_remote_lifecycle(tmp_path, monkeypatch):
    sample(tmp_path / "inbox" / "v1")
    monkeypatch.setenv("DATASET_INBOX", str(tmp_path / "inbox"))

    async def run():
        peer = Device()
        async with serve(peer.handle, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            monkeypatch.setenv(
                "DETECTOR_AGENT_ENDPOINTS", json.dumps({"lab": {"url": f"ws://127.0.0.1:{port}/v1/stream"}})
            )
            app = create_workspace_app(
                Experiments(tmp_path / "db", "http://esa.example", esa_view_url="/esa")
            )
            async with app.router.lifespan_context(app):
                _, s = await request(
                    app,
                    "/api/detector-devices/lab/algorithms",
                    "POST",
                    {"algorithm": "smed", "version": "1", "name": "Monitor"},
                )
                _, info = await request(app, "/api/datasets?directory=v1", "POST", headers=HEADERS)
                _, p = await request(
                    app,
                    "/api/projects",
                    "POST",
                    {
                        "name": "离线实验",
                        "mode": "offline",
                        "dataset_version_id": info["id"],
                        "detector": {"algorithm": "smed", "adapter": "system", "system_id": s["id"]},
                    },
                )
                base = "/projects/" + p["id"] + "/api/offline"
                window = {"channels": ["x"], "start_ns": str(BASE), "end_ns": str(BASE + 30)}

                async def post(route, **extra):
                    return await request(app, base + route, "POST", dict(window, **extra))

                async def wait(init=False):
                    async with asyncio.timeout(6):
                        while True:
                            _, data = await request(app, base + "/runs")
                            row = data["initialization"] if init else data["runs"][0]
                            if row["state"] != "running":
                                return row
                            await asyncio.sleep(0.025)

                assert (await post("/runs"))[0] == 409
                for version in ("V1", "V2"):
                    assert (await post("/initialize", system_id=s["id"], sample_limit=20))[0] == 202
                    init = await wait(True)
                    assert init["state"] == "completed" and init["config_version"] == version, init
                _, configs = await request(app, "/api/projects/" + p["id"] + "/configs")
                assert configs["active"] != init["config_id"] and len(configs["versions"]) == 2
                assert (await request(app, base + "/runs"))[1]["runs"] == []
                assert (await post("/estimate", config_id=init["config_id"]))[1]["rows"] == 10
                assert (await post("/runs", config_id=init["config_id"]))[0] == 202
                row = await wait()
                assert row["state"] == "completed" and row["config_version"] == "V2", row
                assert row["starts"]["x"] == str(BASE + 20) and row["scored"] == 9
                _, wave = await post("/wave?run_id=" + row["id"])
                status, review = await request(app, base + "/runs/" + row["id"] + "/review")
                assert status == 200 and review["channels"]["x"]["scored"] == 9
                assert wave["scores"]["rows"] == 10
                assert wave["scores"]["points"][-1] == [str(BASE + 29), None, None]
                for peer.mode, state in [
                    ("shift", "failed"),
                    ("interrupt", "interrupted"),
                    ("wait", "cancelled"),
                ]:
                    status, job = await post("/runs")
                    assert status == 202
                    if peer.mode == "wait":
                        await asyncio.wait_for(peer.waiting.wait(), 3)
                        assert (await post("/runs"))[0] == 409
                        assert (await request(app, base + "/runs/" + job["id"] + "/cancel", "POST"))[0] == 200
                    row = await wait()
                    assert row["state"] == state and row["config_version"] == "V1", row
                    assert (await post("/wave?run_id=" + row["id"]))[0] == 404

    asyncio.run(run())


def test_unselected_configured_channel(tmp_path):
    store = ResultStore(
        tmp_path, {"config_version": "V1", "channels": {"x": {"decision": {"threshold": 0.5}}, "unused": {}}}
    )
    store.counts["x"] = {"samples": 1, "scored": 0, "missing": 0, "alarms": 0}
    reply = {
        "status": "completed",
        "input_complete": True,
        "config_version": "V1",
        "events": [],
        "channels": {**store.counts, "unused": {"samples": 0, "scored": 0, "missing": 0, "alarms": 0}},
    }
    assert set(store.complete(reply)) == {"x"}
    reply["channels"]["unused"]["samples"] = 1
    with pytest.raises(ValueError):
        store.complete(reply)
