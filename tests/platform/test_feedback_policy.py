import asyncio
from types import SimpleNamespace

import pytest

from backend.api.projects import create_workspace_app
from backend.detectors.websocket import StreamDetector
from backend.evaluation.worker import Experiments
from test_projects import request


def test_scoped_policy(tmp_path):
    async def run():
        app = create_workspace_app(Experiments(tmp_path, "http://esa.example"))
        async with app.router.lifespan_context(app):
            async def new(name):
                _, p = await request(app, "/api/projects", "POST", {"name": name})
                return "/projects/" + p["id"] + "/api/feedback/policy"
            a, b = await new("one"), await new("two")
            headers = [(b"x-feedback-action", b"policy")]
            assert (await request(app, a, "POST", {}))[0] == 403
            assert (await request(app, a, "POST", {"min_seconds": 0}, headers))[0] == 422
            assert (await request(app, a, "POST", {"min_seconds": 25}, headers))[0] == 200
            assert (await request(app, a, "POST", {}, headers))[0] == 409
            assert (await request(app, a))[1]["min_seconds"] == 25
            assert (await request(app, b))[1]["min_seconds"] is None
    asyncio.run(run())


def test_status_independent_from_scores():
    target = SimpleNamespace(inputs={"s":["x"]}, sessions={"s":("a", 4)}, last_status={},
                             first_time={"s":0}, rates={"s":2})
    row = dict(session_id="a", channel="s.x", seq=2, timestamp=1, status="running", valid=True)
    StreamDetector.validate_status(target, row)
    for bad in [row, dict(row, seq=3, timestamp=1.5, status="warmup"), dict(row, seq=4)]:
        with pytest.raises(ValueError):
            StreamDetector.validate_status(target, bad)
