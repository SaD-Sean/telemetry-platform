import asyncio
import hashlib
import json

import pytest
from websockets.asyncio.server import serve

from backend.detectors.models import confirm
from backend.evaluation.worker import Experiments
from backend.api.projects import create_workspace_app
from tools.websocket.peer import demo_peer
from test_projects import request


def test_whole_system_versions_and_replay(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.evaluation.worker.score_http", lambda *_: {"metrics": {"f0_5": .8}})

    async def run():
        async with serve(demo_peer, "127.0.0.1", 0) as server:
            url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/v1/stream"
            monkeypatch.setenv("DETECTOR_AGENT_ENDPOINTS", json.dumps({"lab": {"url": url}}))
            root = "/api/detector-devices/lab/algorithms"
            app = create_workspace_app(Experiments(tmp_path, "http://esa.example"))
            async with app.router.lifespan_context(app):
                definition = dict(name="Monitor", version="1.0", algorithm="monitor-demo")
                status, s = await request(app, root, "POST", definition)
                assert status == 201
                assert (await request(app, root, "POST", definition))[0] == 409
                assert (await request(app, root, "POST", dict(definition, endpoint="default")))[0] == 422
                detector = dict(adapter="system", algorithm="monitor-demo", system_id=s["id"])
                _, saved = await request(app, "/api/projects", "POST", dict(name="test", detector=detector))
                prefix = "/projects/" + saved["id"] + "/api/"
                assert (await request(app, prefix+"agent/run", "POST", dict(duration=2)))[0] == 409
                path = "/api/projects/" + saved["id"] + "/configs"
                _, other = await request(app, "/api/projects", "POST", dict(name="other", detector=detector))
                path2 = "/api/projects/" + other["id"] + "/configs"
                rules = {"gyroscope." + k: {"algorithm": "absolute-demo" if k == "y" else "delta-demo"}
                         for k in "xyz"}
                text = json.dumps({"channels": rules})
                item = dict(system_id=s["id"], version="V1", format="json", content=text)
                status, first = await request(app, path, "POST", item)
                assert status == 201 and first["sha256"] == hashlib.sha256(text.encode()).hexdigest()
                assert (await request(app, path, "POST", item))[0] == 409
                raw = "unknown_to_platform: true\n"
                _, second = await request(app, path, "POST", dict(system_id=s["id"], version="V2", content=raw, format="yaml"))
                version = path + "/"
                _, diff = await request(app, version + second["id"] + "?compare=" + first["id"])
                assert diff["content"] == raw and "+unknown_to_platform: true" in diff["diff"]
                assert (await request(app, path2))[1]["versions"] == []
                _, own = await request(app, path2, "POST", dict(item, content="{}"))
                assert own["id"] != first["id"]
                assert (await request(app, path2 + "/" + first["id"]))[0] == 404
                assert (await request(app, path2 + "/" + second["id"] + "/active", "PUT"))[0] == 404
                assert (await request(app, version + second["id"] + "/active", "PUT"))[0] == 200
                assert (await request(app, path2))[1]["active"] == own["id"]
                assert (await request(app, version + first["id"] + "/active", "PUT"))[1]["active"] == first["id"]
            app = create_workspace_app(Experiments(tmp_path, "http://esa.example"))
            async with app.router.lifespan_context(app):
                assert (await request(app, prefix+"agent/run", "POST", dict(duration=2)))[0] == 202
                async with asyncio.timeout(12):
                    while (state := (await request(app, prefix+"agent"))[1])["active"]:
                        await asyncio.sleep(.1)
                trial = state["episode"]
                assert trial["phase"] == "completed", trial.get("error")
                assert "content" not in trial["registration"]["configuration"]
                _, snapshot = await request(app, prefix+"configurations?run_id="+trial["run_id"])
                assert snapshot["registration"]["configuration"]["content"] == text
                assert trial["score_count"] == 60
                _, data = await request(app, path)
                versions = {v["version"]: v for v in data["versions"]}
                assert versions["V1"]["report"]["metrics"]["f0_5"] == .8
                assert versions["V2"]["report"] is None
    asyncio.run(run())


def test_config_confirmation():
    system = dict(version="1", configuration=dict(id="a", sha256="b"))
    ready = dict(system_version="1", config_id="a", config_sha256="b")
    confirm(system, ready)
    for key in ready:
        with pytest.raises(ValueError):
            confirm(system, {**ready, key: "other"})


def test_migrate_bound_config_to_separate_projects():
    import sqlite3
    from backend.configs import store

    db = sqlite3.connect(":memory:", isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE projects(id TEXT PRIMARY KEY, detector TEXT)")
    db.execute("""CREATE TABLE system_configs(id,system_id,version,source,note,format,content,sha256,created,selected)""")
    db.execute("INSERT INTO system_configs VALUES ('v','s','V1','manual','','json','{}','digest',0,1)")
    for key in ("a","b"):
        db.execute("INSERT INTO projects VALUES (?,?)", (key,json.dumps(dict(adapter="system",config_id="v"))))
    store.initialize(db)
    store.initialize(db)
    assert store.config(db, "a", "s", "v")["content"] == "{}"
    db.execute("DELETE FROM projects WHERE id='a'")
    assert db.execute("SELECT project_id FROM experiment_configs").fetchone()[0] == "b"
    db.close()


def test_read_device_config(tmp_path, monkeypatch):
    async def run():
        replies = iter([("{}", False), ("{}", True), ("{}", True), ('{"new":1}', True)])

        async def board(ws):
            req = json.loads(await ws.recv())
            assert req.pop("type") == "get_configuration"
            text, valid = next(replies)
            digest = hashlib.sha256(text.encode()).hexdigest()
            await ws.send(json.dumps(dict(req, type="configuration", format="json",
                                          sha256=digest if valid else "bad", content=text)))

        async with serve(board, "127.0.0.1", 0) as server:
            url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/v1/stream"
            monkeypatch.setenv("DETECTOR_AGENT_ENDPOINTS", json.dumps({"lab": {"url": url}}))
            app = create_workspace_app(Experiments(tmp_path, "http://esa.example"))
            async with app.router.lifespan_context(app):
                _, s = await request(app, "/api/detector-devices/lab/algorithms", "POST",
                                     dict(name="Monitor", version="1", algorithm="smed"))
                d = dict(adapter="system", algorithm="smed", system_id=s["id"])
                _, p = await request(app, "/api/projects", "POST", dict(name="test", detector=d))
                path = "/api/projects/" + p["id"] + "/configs"
                read = path + "/device?system_id=" + s["id"]
                assert (await request(app, read, "POST"))[0] == 502
                for expected in [True, False, True]:
                    assert (await request(app, read, "POST"))[1]["created"] is expected
                _, state = await request(app, path)
                assert [v["version"] for v in state["versions"]] == ["V2", "V1"]
                assert state["active"] == state["versions"][1]["id"]
    asyncio.run(run())
