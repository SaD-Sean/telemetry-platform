import asyncio
import json

import pytest
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

from test_projects import request

from backend.detectors.models import DetectorConfig
from backend.evaluation.worker import Experiments
from backend.api.projects import create_workspace_app
from backend.detectors.registry import make_target
from tools.websocket.peer import demo_peer
from backend.detectors.websocket import StreamDetector, StreamTarget


def test_single_connection_experiment(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.evaluation.worker.score_http", lambda *_: {"metrics": {"f0_5": 1}})
    connections = []

    async def peer(ws):
        connections.append(ws)
        await demo_peer(ws)

    async def run():
        async with serve(peer, "127.0.0.1", 0) as server:
            url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/v1/stream"
            monkeypatch.setenv("DETECTOR_AGENT_ENDPOINTS", json.dumps({"test": {"url": url}}))
            app = create_workspace_app(Experiments(tmp_path, "http://esa.example"))
            async with app.router.lifespan_context(app):
                _, catalog = await request(app, "/api/algorithms")
                assert catalog["endpoints"][-1]["transport"] == "websocket"
                item = dict(algorithm="delta-demo", name="WS", endpoint="test")
                assert (await request(app, "/api/algorithms", "POST", item))[0] == 201
                project = dict(name="WS", detector=dict(adapter="agent", algorithm="delta-demo"))
                _, saved = await request(app, "/api/projects", "POST", project)
                base = "/projects/" + saved["id"] + "/api"
                fault = dict(start_seq=3, axis="x", kind="offset", amplitude=.02, duration_s=.4)
                config = dict(duration=2, settings=dict(auto_mode="off", fault_plan=[fault]))
                assert (await request(app, base + "/agent/run", "POST", config))[0] == 202
                async with asyncio.timeout(10):
                    while True:
                        _, state = await request(app, base + "/agent")
                        if not state["active"]:
                            break
                        await asyncio.sleep(.05)
                episode = state["episode"]
                assert episode["phase"] == "completed", episode.get("error")
                assert len(connections) == 1 and episode["websocket_url"] == url
                assert "udp_endpoint" not in episode and episode["prediction_count"] == 2
                assert episode["score_count"] == 60
                query = "?run_id=" + episode["run_id"]
                _, runs = await request(app, base + "/runs")
                assert [r["run_id"] for r in runs["records"]] == [episode["run_id"]]
                for name in ("telemetry", "ground-truth", "metrics", "scores", "alerts", "configurations"):
                    assert (await request(app, "/api/" + name + query))[0] == 404
                async def get(name, suffix=""):
                    status, data = await request(app, base + "/" + name + query + suffix)
                    assert status == 200, data
                    return data
                assert len((await get("scores"))["records"]) == 60
                assert len((await get("alerts"))["records"]) == 2
                assert (await get("metrics"))["records"][0]["evaluation_id"] == episode["evaluation_id"]
                assert (await get("configurations"))["settings"]["gyroscope"]["fault_plan"][0]["start_seq"] == 3
                first = await get("telemetry", "&limit=3")
                assert first["has_more"] and "faults" not in first["records"][0]
                truth = await get("ground-truth", "&after=" + str(first["next_cursor"]))
                assert truth["records"][0]["seq"] == 3 and truth["records"][0]["is_anomaly"]
                assert (await request(app, base + "/scores" + query + "&limit=0"))[0] == 422
                path = "/trials/" + episode["run_id"] + "/scores"
                assert (await request(app, "/api" + path))[0] == 404
                rows, cursor = [], -1
                while True:
                    _, page = await request(app, base + path + f"?limit=7&after={cursor}")
                    rows.extend(page["records"])
                    if not page["has_more"]:
                        break
                    assert page["next_cursor"] > cursor
                    cursor = page["next_cursor"]
                assert len(rows) == len({(r["channel"], r["seq"]) for r in rows}) == 60
                assert all(not r["ready"] and r["value"] is None for r in rows[:3])
                assert all(r["ready"] for r in rows[3:])
    asyncio.run(run())


@pytest.mark.parametrize("failure", ["disconnect", "wrong_id", "missing_sample", "bad_score"])
def test_reject_broken_stream(failure):
    async def peer(ws):
        start = json.loads(await ws.recv())
        stream = start["stream_id"]
        await ws.send(json.dumps(dict(type="ready", stream_id=stream, protocol=1)))
        frame = json.loads(await ws.recv())
        assert frame["type"] == "telemetry"
        await ws.recv()
        if failure == "wrong_id":
            await ws.send(json.dumps(dict(type="completed", stream_id="other")))
        if failure == "missing_sample":
            await ws.send(json.dumps(dict(type="completed", stream_id=stream, inputs=[], input_complete=False)))
        if failure == "bad_score":
            row = dict(type="score", channel="gyroscope.x", session_id="s", seq=0, timestamp=1, ready=False, value=0)
            await ws.send(json.dumps(dict(type="results", stream_id=stream, items=[row])))

    async def run():
        async with serve(peer, "127.0.0.1", 0) as server:
            url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/v1/stream"
            detector = StreamDetector(StreamTarget(url), DetectorConfig(adapter="agent", algorithm="delta-demo"))
            try:
                await detector.prepare("run", {"gyroscope": 10})
                detector.submit(dict(sensor="gyroscope", session_id="s", seq=0, t_s=1, values={"x": 1}))
                with pytest.raises((ValueError, RuntimeError, ConnectionClosed)):
                    await detector.finish({"gyroscope": ("s", 10, 1)}, 1)
            finally:
                await detector.close()

    asyncio.run(run())


def test_reject_http_and_credentials():
    with pytest.raises(ValueError):
        make_target("http://localhost:8100")
    with pytest.raises(ValueError):
        make_target("ws://user:password@localhost:8100/v1/stream")
