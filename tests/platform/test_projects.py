import asyncio
import json
from types import SimpleNamespace
from urllib.parse import urlsplit

from backend.core import Settings
from backend.evaluation.worker import Experiments
from backend.evaluation.models import DetectionReport
from backend.api.projects import create_workspace_app


async def request(app, url, method="GET", payload=None, headers=()):
    url = urlsplit(url)
    body = json.dumps(payload).encode() if payload is not None else b""
    scope = {"type": "http", "http_version": "1.1", "method": method, "scheme": "http",
             "root_path": "", "path": url.path, "query_string": url.query.encode(),
             "headers": [(b"host", b"test"), (b"content-type", b"application/json"), *headers]}
    responses = []

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message):
        responses.append(message)

    await app(scope, receive, send)
    status = responses[0]["status"]
    content = b"".join(message.get("body", b"") for message in responses[1:])
    return status, (json.loads(content) if b"application/json" in dict(responses[0]["headers"]).get(
        b"content-type", b"") else content)


def test_simulation_is_the_only_generator_entry(tmp_path):
    async def run():
        app = create_workspace_app(Experiments(tmp_path, "http://esa.example", esa_view_url="/esa"))
        async with app.router.lifespan_context(app):
            _, project = await request(app, "/api/projects", "POST", {"name": "仿真页面"})
            status, body = await request(app, f"/projects/{project['id']}/?tab=generator")
            assert status == 200
            html = body.decode()
            assert 'id="tab-simulation"' in html and 'id="tab-generator"' not in html
            assert 'id="agent-form"' not in html and "chart.js" not in html
            assert html.index('id="simulation-view"') < html.index('id="evaluator-view"')
            assert 'id="app-view"' in html

    asyncio.run(run())


def test_project_trials_are_isolated_durable_and_deletable(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.evaluation.worker.score_http", lambda _url, _payload: {"metrics": {"f0_5": 1}})

    def workspace():
        return create_workspace_app(Experiments(tmp_path, "http://esa.example", esa_view_url="/esa"))

    async def run():
        async def finished(app, prefix):
            async with asyncio.timeout(12):
                while True:
                    _, state = await request(app, prefix + "/api/agent")
                    if not state["active"]:
                        return state["episode"]
                    await asyncio.sleep(.05)

        app = workspace()
        async with app.router.lifespan_context(app):
            assert b"project-list" in (await request(app, "/"))[1]
            _, a = await request(app, "/api/projects", "POST", {"name": "实验 A"})
            _, b = await request(app, "/api/projects", "POST", {"name": "实验 B"})
            prefix = lambda item: f"/projects/{item['id']}"
            a_prefix, b_prefix = prefix(a), prefix(b)
            assert b'data-project="' + a["id"].encode() + b'"' in (await request(app, a_prefix + "/"))[1]
            assert (await request(app, a_prefix + "/api/agent/run", "POST", {"duration": 1}))[0] == 202
            assert (await request(app, b_prefix + "/api/agent/run", "POST", {"duration": 1}))[0] == 409
            assert (await request(app, "/api/projects/" + a["id"], "DELETE"))[0] == 409
            _, renamed = await request(app, "/api/projects/" + a["id"], "PUT", {"name": "改名后的实验 A"})
            assert renamed["id"] == a["id"]
            trial = await finished(app, a_prefix)
            assert trial["phase"] == "completed", trial
            aid = trial["evaluation_id"]
            assert trial["detector_version"] == "startup-mad/v1"
            assert trial["settings"]["gyroscope"]["episode_seconds"] == 1
            assert trial["evaluation_url"].startswith(f"/esa{a_prefix}/")
            assert (await request(app, b_prefix + "/api/evaluations/" + aid))[0] == 404
            assert (await request(app, "/api/evaluations/" + aid))[0] == 404
            _, records = await request(app, a_prefix + "/api/evaluations?algorithm=startup-mad%2Fv1")
            assert [record["id"] for record in records["records"]] == [aid]
            assert (await request(app, b_prefix + "/api/evaluations/clear", "POST", {"scope": "all"}))[1]["deleted"] == 0
            assert (await request(app, a_prefix + "/api/evaluations/" + aid))[0] == 200
            assert (await request(app, b_prefix + "/api/agent/run", "POST", {"duration": 1}))[0] == 202
            other = await finished(app, b_prefix)
            assert other["phase"] == "completed", other
            bid = other["evaluation_id"]
            assert (tmp_path / "projects" / b["id"] / "results" / f"{bid}.json").is_file()
            assert (await request(app, a_prefix + "/api/evaluations/" + bid))[0] == 404

        restarted = workspace()
        async with restarted.router.lifespan_context(restarted):
            _, saved = await request(restarted, a_prefix + "/api/agent")
            assert saved["episode"]["evaluation_id"] == aid
            assert (await request(restarted, "/api/projects/" + b["id"], "DELETE"))[0] == 204
            assert (await request(restarted, b_prefix + "/api/evaluations"))[0] == 404
            assert (await request(restarted, a_prefix + "/api/evaluations/" + aid))[0] == 200
            assert not (tmp_path / "projects" / b["id"]).exists()

    asyncio.run(run())


def test_existing_records_keep_their_ids_and_urls_in_legacy_workspace(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.evaluation.worker.score_http", lambda _url, _payload: {"metrics": {"f0_5": None}})
    store = Experiments(tmp_path, "http://esa.example", esa_view_url="/esa", local_detector=False)
    store.open()
    try:
        epoch = 1767225600
        sim = SimpleNamespace(run_id="1" * 32, epoch=epoch, backend="native", settings=Settings(sample_rate_hz=1))
        store.register(sim, "old-run")
        store.append(dict(run_id=sim.run_id, seq=0, sensor="gyroscope", t_s=epoch, values=dict(x=0, y=0, z=0), faults=[]))
        store.end(sim.run_id)
        report = store.submit(DetectionReport(session_id=sim.run_id, start_s=epoch, end_s=epoch + 1,
                                             report_id="old-report", predictions=[]))
        asyncio.run(store.process_reports())
    finally:
        store.close()

    async def check():
        app = create_workspace_app(Experiments(tmp_path, "http://esa.example", esa_view_url="/esa", local_detector=False))
        async with app.router.lifespan_context(app):
            url = "/api/evaluations/" + report["id"]
            assert (await request(app, url)) == (await request(app, "/projects/legacy" + url))
            status, record = await request(app, "/projects/legacy" + url)
            assert status == 200 and record["url"] == f"/esa/?evaluation_id={report['id']}#curves"
            assert (tmp_path / "results" / f"{report['id']}.json").is_file()

    asyncio.run(check())


def test_registry_persistence_and_project_references(tmp_path, monkeypatch):
    monkeypatch.delenv("DETECTOR_AGENT_ENDPOINTS", raising=False)
    item = dict(algorithm="demo", name="示例算法", version="1")
    project = dict(name="新实验", detector={"adapter": "agent", "algorithm": "demo"})

    async def run():
        app = create_workspace_app(Experiments(tmp_path, "http://esa.example"))
        async with app.router.lifespan_context(app):
            assert (await request(app, "/algorithms"))[0] == 200
            assert (await request(app, "/api/algorithms", "POST", item))[0] == 201
            assert (await request(app, "/api/algorithms", "POST", item))[0] == 409
            assert (await request(app, "/api/projects", "POST", project))[0] == 422
            for invalid in (dict(item, algorithm="../a"), dict(item, endpoint="http://unknown")):
                assert (await request(app, "/api/algorithms", "POST", invalid))[0] == 422
            assert (await request(app, "/api/algorithms/smed", "DELETE"))[0] == 409

        app = create_workspace_app(Experiments(tmp_path, "http://esa.example"), agent=SimpleNamespace())
        async with app.router.lifespan_context(app):
            _, result = await request(app, "/api/algorithms")
            assert any(row["algorithm"] == "demo" and row["available"] for row in result["algorithms"])
            status, saved = await request(app, "/api/projects", "POST", project)
            assert status == 201
            assert (await request(app, "/api/algorithms/demo", "DELETE"))[0] == 409
            path = "/api/projects/" + saved["id"]
            local = dict(name="本地实验", detector={"adapter": "local", "algorithm": "startup-mad"})
            assert (await request(app, path, "PUT", local))[0] == 200
            assert (await request(app, "/api/algorithms/demo", "DELETE"))[0] == 204
            assert (await request(app, path, "PUT", project))[0] == 404

    asyncio.run(run())


def test_feedback_scope_and_assets(monkeypatch):
    from backend.api import feedback
    from backend.app import create_app
    from fastapi import Response

    calls = []

    def fake(url, path, mime, method="GET"):
        assert (method == "POST") == path.startswith("/api/feedback/optimize?")
        calls.append((url, path))
        return Response(b"{}", media_type=mime)

    monkeypatch.setenv("FEEDBACK_URL", "http://localhost:8766/")
    monkeypatch.setattr(feedback, "fetch", fake)
    app = create_app(project_id="first")

    async def run():
        for query in ("?project=second", "?evaluation_id=a&evaluation_id=b", "?evaluation_id="):
            assert (await request(app, "/api/feedback/results" + query))[0] == 400
        assert (await request(app, "/static/feedback/service.py"))[0] == 404
        assert not calls
        assert (await request(app, "/api/feedback/results?evaluation_id=abc"))[0] == 200
        assert calls[-1] == ("http://localhost:8766", "/api/feedback/results?project=first&evaluation_id=abc")
        endpoint = "/api/feedback/optimize?evaluation_id=abc"
        headers = [(b"x-feedback-action", b"preview")]
        assert (await request(app, endpoint))[0] == 405
        assert (await request(app, endpoint, "POST"))[0] == 400
        assert (await request(app, endpoint+"&project=x", "POST", headers=headers))[0] == 400
        assert (await request(app, endpoint, "POST", headers=headers))[0] == 200
        assert calls[-1][1] == "/api/feedback/optimize?project=first&evaluation_id=abc"
        ai = [(b"x-feedback-action", b"deepseek")]
        assert (await request(app, endpoint, "POST", headers=ai))[0] == 200
        assert calls[-1][1] == "/api/feedback/optimize?project=first&evaluation_id=abc&mode=deepseek"
        assert (await request(app, endpoint+"&channel=g.x", "POST", headers=ai))[0] == 200
        assert calls[-1][1].endswith("&channel=g.x&mode=deepseek")
        for query in ("&channel=", "&channel=a&channel=b"):
            assert (await request(app, endpoint+query, "POST", headers=headers))[0] == 400
        assert (await request(app, endpoint+"&mode=deepseek", "POST", headers=headers))[0] == 400
        assert (await request(app, endpoint, "POST", headers=[(b"x-feedback-action", b"apply")]))[0] == 400
        for path in ("feedback", "apps/feedback"):
            for name in ("index.js", "feedback.css", "chart.js", "view.html", "workspace.js"):
                assert (await request(app, f"/static/{path}/{name}"))[0] == 200
                assert calls[-1][1] == "/frontend/" + name

    asyncio.run(run())
