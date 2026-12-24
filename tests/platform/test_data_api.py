import asyncio
import json
import socket

from backend.core import DEVICES
from backend.evaluation.worker import Experiments
from backend.api.projects import create_workspace_app
from backend.simulation.client import fetch
from test_projects import request


def test_catalog_compatibility():
    assert json.loads(fetch("/health"))["protocol"] == 1
    live = json.loads(fetch("/v1/devices"))
    assert set(live) == set(DEVICES)
    for name, metadata in live.items():
        assert metadata == {key: DEVICES[name][key] for key in metadata}


def test_offline_history_and_independent_device(tmp_path, monkeypatch):
    async def run():
        app = create_workspace_app(Experiments(tmp_path, "http://esa.example", local_detector=False))
        async with app.router.lifespan_context(app):
            _, project = await request(app, "/api/projects", "POST", {"name": "离线历史"})
            root = "/projects/" + project["id"] + "/"
            base = root + "api/"
            status, state = await request(app, base + "run", "POST", dict(
                auto_mode="off", record_mode="full", sample_rate_hz=20))
            assert status == 200
            await asyncio.sleep(.2)
            assert (await request(app, base + "run/pause", "POST"))[0] == 200
            assert (await request(app, base + "run/resume", "POST"))[0] == 200
            assert (await request(app, base + "run/stop", "POST"))[0] == 200
            sid = state["run_id"]
            query = "?run_id=" + sid
            with socket.socket() as closed:
                closed.bind(("127.0.0.1", 0))
                monkeypatch.setenv("SIMULATION_URL", f"http://127.0.0.1:{closed.getsockname()[1]}")
                status, html = await request(app, root)
                assert status == 200 and b"simulation-view" in html and b"evaluator-view" in html
                assert (await request(app, base + "run", "POST", {}))[0] == 503
                assert (await request(app, base + "runs"))[1]["records"][0]["run_id"] == sid
                rows = (await request(app, base + "telemetry" + query))[1]["records"]
                assert rows and rows[0]["session_id"] == sid
                assert (await request(app, base + "scores" + query))[1]["records"] == []
                assert (await request(app, base + "telemetry" + query + "&sensor=battery"))[0] == 404
                assert (await request(app, base + "evaluations"))[0] == 200
    asyncio.run(run())
