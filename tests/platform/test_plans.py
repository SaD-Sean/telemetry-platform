import asyncio
import json

import pytest
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

from backend.detectors.models import DetectorConfig
from backend.detectors.websocket import StreamDetector, StreamTarget

from backend.evaluation.worker import Experiments
from backend.api.projects import create_workspace_app
from tools.websocket.peer import demo_peer
from test_projects import request


def test_versioned_channel_plans(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.evaluation.worker.score_http", lambda *_: {"metrics": {"f0_5": 1}})

    async def run():
        async with serve(demo_peer, "127.0.0.1", 0) as server:
            url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/v1/stream"
            monkeypatch.setenv("DETECTOR_AGENT_ENDPOINTS", json.dumps({"lab": {"url": url}}))
            app = create_workspace_app(Experiments(tmp_path, "http://esa.example"))
            async with app.router.lifespan_context(app):
                assert (await request(app, "/api/detector-devices", "PUT", dict(endpoint="lab", name="Lab")))[0] == 200
                assert (await request(app, "/api/detector-devices/sync?endpoint=lab", "POST"))[1]["count"] == 2
                rule = dict(algorithm="delta-demo", threshold=1, params={"gain": 2})
                config = dict(name="demo", endpoint="lab", channels={
                    "gyroscope.x": rule, "gyroscope.y": dict(algorithm="absolute-demo", threshold=1)})
                for invalid in (dict(config, channels={"fake.x": rule}),
                                dict(config, channels={"gyroscope.x": dict(rule, params={"gain": 200})}),
                                dict(config, endpoint="default")):
                    assert (await request(app, "/api/schemes", "POST", invalid))[0] == 422
                status, first = await request(app, "/api/schemes", "POST", config)
                assert status == 201 and first["version"] == 1
                rule["threshold"] = 2
                config.update(parent=first["id"])
                _, second = await request(app, "/api/schemes", "POST", config)
                assert second["version"] == 2
                assert (await request(app, "/api/schemes", "POST", config))[0] == 409
                assert (await request(app, "/api/algorithms/delta-demo", "DELETE"))[0] == 409
                project = dict(name="A", detector=dict(adapter="scheme", algorithm=first["id"]))
                status, saved = await request(app, "/api/projects", "POST", project)
                assert status == 201, saved
                prefix = "/projects/" + saved["id"] + "/api/"
            app = create_workspace_app(Experiments(tmp_path, "http://esa.example"))
            async with app.router.lifespan_context(app):
                assert (await request(app, prefix+"agent/run", "POST", dict(sensors=["battery"])))[0] == 422
                assert (await request(app, prefix+"agent/run", "POST", dict(duration=2)))[0] == 202
                async with asyncio.timeout(10):
                    while (state := (await request(app, prefix+"agent"))[1])["active"]:
                        await asyncio.sleep(.1)
                episode = state["episode"]
                assert episode["phase"] == "completed", episode.get("error")
                snapshot = episode["registration"]["scheme"]
                assert snapshot["id"] == first["id"] and snapshot["channels"]["gyroscope.x"]["threshold"] == 1
                _, scores = await request(app, prefix+"scores?run_id="+episode["run_id"])
                rows = scores["records"]
                assert len(rows) == 40
                assert {r["channel"]: r["ready"] for r in rows if r["seq"] == 0} == {
                    "gyroscope.x": False, "gyroscope.y": True}
    asyncio.run(run())

def test_device_trust_and_reject_http(tmp_path, monkeypatch):
    monkeypatch.delenv("DETECTOR_ALLOWED_URLS", raising=False)
    async def run():
        body = dict(endpoint="board", name="板卡", url="ws://192.0.2.1:8101/v1/stream")
        sync = "/api/detector-devices/sync?endpoint=board"
        app = create_workspace_app(Experiments(tmp_path, "http://esa.example"))
        async with app.router.lifespan_context(app):
            for bad in [dict(body, url="http://192.0.2.1:8100"), dict(body, udp_port=18001)]:
                assert (await request(app, "/api/detector-devices", "POST", bad))[0] == 422
            status, row = await request(app, "/api/detector-devices", "POST", body)
            assert status == 201 and not row["configured"]
            assert (await request(app, sync, "POST"))[0] == 422
            assert (await request(app, "/api/detector-devices", "POST", body))[0] == 409
    asyncio.run(run())


def test_unconfirmed_scheme_never_streams():
    frames = []

    async def old_device(ws):
        start = json.loads(await ws.recv())
        await ws.send(json.dumps(dict(type="ready", stream_id=start["stream_id"], protocol=1)))
        try:
            frames.append(await ws.recv())
        except ConnectionClosed:
            pass

    async def run():
        async with serve(old_device, "127.0.0.1", 0) as server:
            url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/v1/stream"
            config = DetectorConfig(adapter="scheme", algorithm="test-v1")
            detector = StreamDetector(StreamTarget(url), config)
            detector.scheme = {"id": "test-v1"}
            try:
                with pytest.raises(ValueError, match="未确认"):
                    await detector.prepare("run", {"gyroscope": 10})
            finally:
                await detector.close()
        assert frames == []
    asyncio.run(run())
