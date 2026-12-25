import asyncio
import json
from io import BytesIO
from zipfile import ZipFile

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from test_projects import request

from backend.api.projects import create_workspace_app
from backend.evaluation.worker import Experiments
from backend.offline.dataset import unpack, validate
from backend.offline.runner import LocalJob, Window, series

BASE = 1704067200000000000
HEADERS = [(b"x-dataset-action", b"import")]


def sample(folder, version="1", complete=True):
    (folder / "channels").mkdir(parents=True)
    meta = dict(name="姿态", version=version, start_time=str(BASE), end_time=str(BASE + 29))
    if complete is not None:
        meta["labels_complete"] = complete
        pq.write_table(
            pa.table(
                dict(
                    event_id=["e", "e"],
                    channel_id=["x", "mode"],
                    start_time=[BASE + 20, BASE + 21],
                    end_time=[BASE + 21, BASE + 21],
                )
            ),
            folder / "labels.parquet",
        )
        (folder / "anomaly_types.json").write_text('{"events":[{"event_id":"e","category":"anomaly"}]}')
    (folder / "metadata.json").write_text(json.dumps(meta))
    (folder / "channels.json").write_text(
        json.dumps(
            dict(
                channels=[
                    dict(channel_id="x", data_type="float32", semantic_type="continuous"),
                    dict(channel_id="mode", data_type="boolean", semantic_type="boolean"),
                ]
            )
        )
    )
    for key, vals in [
        ("x", pa.array([1] * 20 + [8, 8] + [1] * 7 + [None], type=pa.float32())),
        ("mode", pa.array([False] * 21 + [True] * 9)),
    ]:
        pq.write_table(
            pa.table(dict(timestamp=range(BASE, BASE + 30), value=vals)),
            folder / "channels" / (key + ".parquet"),
            row_group_size=7,
        )
    return folder


def test_fixed_binding_and_batch(tmp_path, monkeypatch):
    monkeypatch.setenv("DATASET_INBOX", str(tmp_path / "inbox"))
    folder = sample(tmp_path / "inbox" / "v1")
    sample(tmp_path / "inbox" / "v2", "2", False)

    def workspace():
        return create_workspace_app(Experiments(tmp_path / "db", "http://esa.example", esa_view_url="/esa"))

    async def run():
        app = workspace()
        async with app.router.lifespan_context(app):

            async def register(name):
                status, info = await request(app, "/api/datasets?directory=" + name, "POST", headers=HEADERS)
                assert status == 201, info
                return info["id"]

            key = await register("v1")
            assert key == await register("v1")
            key2 = await register("v2")
            assert key != key2
            (folder / "metadata.json").write_text((folder / "metadata.json").read_text().rstrip() + " ")
            assert (await request(app, "/api/datasets?directory=v1", "POST", headers=HEADERS))[0] == 409
            (folder / "channels" / "x.parquet").unlink()
            assert (await request(app, "/api/datasets?directory=..", "POST", headers=HEADERS))[0] == 404
            for bad in [
                dict(mode="offline"),
                dict(dataset_version_id=key),
                dict(mode="online", dataset_version_id=key),
            ]:
                assert (await request(app, "/api/projects", "POST", dict(name="bad", **bad)))[0] == 422
            _, online = await request(app, "/api/projects", "POST", dict(name="在线"))
            assert (await request(app, "/projects/" + online["id"] + "/api/offline"))[0] == 409
            status, item = await request(
                app, "/api/projects", "POST", dict(name="离线", mode="offline", dataset_version_id=key)
            )
            assert status == 201 and item["dataset"]["version"] == "1"
            pid = item["id"]
            path = "/api/projects/" + pid
            base = "/projects/" + pid + "/api/offline"
            for bad in [dict(mode="online"), dict(dataset_version_id=key2), dict(dataset_version_id=None)]:
                assert (await request(app, path, "PUT", dict(name="bad", **bad)))[0] == 409
            assert (await request(app, path, "PUT", dict(name="改名")))[1]["dataset"]["id"] == key
            assert (await request(app, "/api/datasets/" + key, "DELETE"))[0] == 409
            assert (await request(app, "/projects/" + pid + "/api/agent/run", "POST", {}))[0] == 404
            assert b"tab-offline" in (await request(app, "/projects/" + pid + "/"))[1]
            info = (await request(app, base))[1]
            assert len(info["events"]) == 1 and len(info["events"][0]["spans"]) == 2
            assert info["channels"][1]["transitions"] == 1
            window = dict(channels=["x"], start_ns=str(BASE), end_ns=str(BASE + 30))
            for channels in [["unknown"], ["../mode"], ["x", "x"]]:
                assert (await request(app, base + "/wave", "POST", dict(window, channels=channels)))[0] == 422
            assert (await request(app, base + "/wave", "POST", dict(window, end_ns=str(BASE + 31))))[0] == 422
            single = dict(window, start_ns=str(BASE + 21), end_ns=str(BASE + 22))
            assert (await request(app, base + "/estimate", "POST", single))[1]["anomalies"] == 1
            assert (await request(app, base + "/wave", "POST", single))[1]["points"] == [[str(BASE + 21), 8]]
            status, job = await request(app, base + "/runs", "POST", window)
            assert status == 202
            assert (await request(app, path, "DELETE"))[0] == 409
            assert (await request(app, base + "/runs/" + job["id"] + "/cancel", "POST", {}))[0] == 200

            async def finish():
                async with asyncio.timeout(5):
                    while True:
                        row = (await request(app, base + "/runs"))[1]["runs"][0]
                        if row["state"] != "running":
                            return row
                        await asyncio.sleep(0.01)

            assert (await finish())["state"] == "cancelled"
            status, job = await request(app, base + "/runs", "POST", window)
            result = await finish()
            assert result["state"] == "completed" and result["alerts"] == 1 and result["processed"] == 30
        app = workspace()
        async with app.router.lifespan_context(app):
            assert (await request(app, path))[1]["dataset"]["id"] == key
            wave = (await request(app, base + "/wave?run_id=" + job["id"], "POST", window))[1]
            status, result = await request(app, base + "/runs/" + job["id"] + "/review")
            assert status == 200 and result["channels"]["x"]["scored"] == 9
            assert result["channels"]["x"]["events"][0]["covered"] == 2
            assert (await request(app, base + "/runs/unknown/review"))[0] == 404
            assert wave["points"][-1][1] is None
            assert wave["scores"]["points"][20] == [str(BASE + 20), 7, True]
            assert (await request(app, path, "DELETE"))[0] == 204
            assert (await request(app, "/api/datasets/" + key, "DELETE"))[0] == 200
            assert folder.exists()

    asyncio.run(run())


@pytest.mark.parametrize("complete", [True, False, None])
def test_zip_and_labels(tmp_path, complete):
    folder = sample(tmp_path / "src", complete=complete)
    archive = BytesIO()
    with ZipFile(archive, "w") as z:
        for p in folder.rglob("*"):
            if p.is_file():
                z.write(p, p.relative_to(tmp_path))
    output = tmp_path / "out"
    output.mkdir()
    unpack(archive, output)
    info, index = validate(output)
    assert info.get("labels_complete") == complete
    assert info["rows"] == 60 and info["event_count"] == (0 if complete is None else 1)
    (output / "labels.parquet").write_bytes(b"bad")
    with pytest.raises(ValueError):
        validate(output)


def test_invalid_zip(tmp_path):
    archive = BytesIO()
    with ZipFile(archive, "w") as z:
        z.writestr("../metadata.json", "{}")
    with pytest.raises(ValueError):
        unpack(archive, tmp_path)


def test_bad_timestamps(tmp_path):
    folder = sample(tmp_path)
    pq.write_table(
        pa.table(dict(timestamp=[BASE, BASE], value=pa.array([0, 1], type=pa.float32()))),
        folder / "channels/x.parquet",
    )
    with pytest.raises(ValueError, match="时间戳"):
        validate(folder)


def test_batch_boundary_and_reduction(tmp_path):
    n = 140000
    folder = sample(tmp_path)
    vals = [0] * n
    vals[131071:131073] = [100, 120]
    path = folder / "channels/x.parquet"
    pq.write_table(pa.table(dict(timestamp=range(BASE, BASE + n), value=vals)), path)
    win = Window(channels=["x"], start_ns=BASE, end_ns=BASE + n)
    assert [str(BASE + 131072), 120] in series(path, win)["points"]
    job = LocalJob()
    job.execute(folder, tmp_path / "result", win)
    assert job.progress["alerts"] == 1
