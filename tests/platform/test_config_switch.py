"""A delayed device response cannot write a configuration into another deployment."""
import asyncio
import hashlib
import json

from websockets.asyncio.server import serve

from backend.api.projects import create_workspace_app
from backend.evaluation.worker import Experiments
from test_projects import request


def test_switch_during_device_read(tmp_path, monkeypatch):
    async def run():
        started, release = asyncio.Event(), asyncio.Event()

        async def board(ws):
            message = json.loads(await ws.recv())
            assert message.pop("type") == "get_configuration"
            started.set()
            await release.wait()
            await ws.send(json.dumps(dict(message, type="configuration", format="json",
                                          sha256=hashlib.sha256(b"{}").hexdigest(), content="{}")))

        async with serve(board, "127.0.0.1", 0) as server:
            url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/stream"
            monkeypatch.setenv("DETECTOR_AGENT_ENDPOINTS", json.dumps({"lab": {"url": url}}))
            app = create_workspace_app(Experiments(tmp_path, "http://esa.example"))
            async with app.router.lifespan_context(app):
                choices = []
                for version in ("1", "2"):
                    status, item = await request(app, "/api/detector-devices/lab/algorithms", "POST",
                                                 dict(name="Monitor", version=version, algorithm="monitor"))
                    assert status == 201
                    choices.append(dict(adapter="system", algorithm="monitor", system_id=item["id"]))
                first, second = choices
                _, project = await request(app, "/api/projects", "POST", dict(name="test", detector=first))
                path = "/api/projects/" + project["id"]
                configs = path + "/configs"
                _, saved = await request(app, configs, "POST", dict(system_id=first["system_id"],
                                                                   version="V1", content='{"a":1}', format="json"))
                pending = asyncio.create_task(request(app, configs + "/device?system_id=" + first["system_id"], "POST"))
                try:
                    await asyncio.wait_for(started.wait(), timeout=5)
                    assert (await request(app, path, "PUT", dict(name="test", detector=second)))[0] == 200
                finally:
                    release.set()
                assert (await pending)[0] == 409
                assert (await request(app, configs))[1]["versions"] == []
                assert (await request(app, path, "PUT", dict(name="test", detector=first)))[0] == 200
                _, state = await request(app, configs)
                assert state["active"] == saved["id"]
                assert [row["id"] for row in state["versions"]] == [saved["id"]]

    asyncio.run(run())
