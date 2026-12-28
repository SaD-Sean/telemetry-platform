import asyncio
import re

from test_offline import BASE, HEADERS, sample
from test_projects import request

from backend.api.projects import create_workspace_app
from backend.evaluation.worker import Experiments


def test_desk_separate_entry_and_scoped_evaluation(tmp_path, monkeypatch):
    monkeypatch.setenv("DATASET_INBOX", str(tmp_path / "inbox"))
    sample(tmp_path / "inbox" / "v1")

    async def run():
        app = create_workspace_app(Experiments(tmp_path / "db", "http://esa.example"))
        async with app.router.lifespan_context(app):
            assert b"/desk/" in (await request(app, "/"))[1]
            status, html = await request(app, "/desk/")
            assert status == 200
            prefix = re.search(rb'(/desk/build-[a-f0-9]+/)main.js', html)[1]
            mount = next(route for route in app.routes if route.name == "desk-assets")
            assert mount.path + "/" == prefix.decode()
            for name in ["main.js", "ui.js", "data.js", "plots.js", "analysis.js",
                         "model.js", "operations.js", "style.css"]:
                response = await mount.app.get_response(name, {"type": "http", "method": "GET", "headers": []})
                assert response.status_code == 200

            _, ds = await request(app, "/api/datasets?directory=v1", "POST", headers=HEADERS)
            root = "/api/datasets/" + ds["id"]
            assert len((await request(app, root + "/explore"))[1]["events"]) == 1
            window = dict(channels=["x"], start_ns=str(BASE), end_ns=str(BASE + 30))
            _, raw = await request(app, root + "/wave", "POST", window)
            assert raw["rows"] == 30 and raw["points"][0][0] == str(BASE)
            bad = dict(window, channels=["../x"])
            assert (await request(app, root + "/wave", "POST", bad))[0] == 422
            assert not (await request(app, "/api/datasets"))[1]["datasets"][0]["references"]

            _, project = await request(app, "/api/projects", "POST", dict(
                name="desk", mode="offline", dataset_version_id=ds["id"],
                detector=dict(adapter="local", algorithm="startup-mad"),
            ))
            pid = project["id"]
            path = f"/projects/{pid}/api/offline/runs"
            _, job = await request(app, path, "POST", window)
            for _ in range(200):
                if (await request(app, path))[1]["runs"][0]["state"] != "running":
                    break
                await asyncio.sleep(.01)
            assert (await request(app, "/api/desk/summary"))[1][pid]["rounds"] == 1
            uri = path + "/" + job["id"]
            full = (await request(app, uri + "/review"))[1]
            assert full["channels"]["x"]["events"][0]["valid"] == 2
            focus = dict(window, channels=["x", "mode"], start_ns=str(BASE + 21), end_ns=str(BASE + 22))
            status, local = await request(app, uri + "/window", "POST", focus)
            assert status == 200
            assert list(local["channels"]) == ["x"]
            assert local["channels"]["x"]["events"][0]["valid"] == 1
            assert local["channels"]["x"]["scored"] == 1
            assert local["channels"]["x"]["normal_scored"] == 0
            assert full["channels"]["x"]["normal_scored"] == 7
            outside = dict(window, channels=["mode"])
            assert not (await request(app, uri + "/window", "POST", outside))[1]["channels"]
            assert (await request(app, uri + "/window", "POST", bad))[0] == 422
            assert (await request(app, uri + "/review"))[1] == full

    asyncio.run(run())
