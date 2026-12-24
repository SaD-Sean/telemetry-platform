from typing import Annotated

from fastapi import HTTPException, Query

from backend.core import SensorName


Limit = Annotated[int, Query(ge=1, le=1000)]
Cursor = Annotated[int, Query(ge=-1, lt=2**63)]
RunId = Annotated[str, Query(min_length=1, max_length=128)]


def register_data_routes(app, require_experiments):
    def queries():
        return require_experiments().queries

    @app.get("/api/runs")
    async def runs(offset: int = Query(0, ge=0, lt=2**63), limit: Limit = 50):
        return queries().runs(offset, limit)

    @app.get("/api/configurations")
    async def configurations(run_id: RunId):
        return queries().configurations(run_id)

    @app.get("/api/telemetry")
    async def telemetry(run_id: RunId, sensor: SensorName | None = None, after: Cursor = -1, limit: Limit = 100):
        return queries().samples(run_id, sensor, after, limit, False)

    @app.get("/api/ground-truth")
    async def ground_truth(run_id: RunId, sensor: SensorName | None = None, after: Cursor = -1, limit: Limit = 100):
        return queries().samples(run_id, sensor, after, limit, True)

    @app.get("/api/scores")
    async def scores(run_id: RunId, after: Cursor = -1, limit: Limit = 100):
        return queries().scores(run_id, after, limit)

    @app.get("/api/detector-status")
    async def detector_status(run_id: RunId, after: Cursor = -1, limit: Limit = 100):
        return queries().detector_status(run_id, after, limit)

    @app.get("/api/alerts")
    async def alerts(run_id: RunId, after: Cursor = -1, limit: Limit = 100):
        return queries().alerts(run_id, after, limit)

    @app.get("/api/metrics")
    async def metrics(run_id: RunId, after: Cursor = -1, limit: Limit = 100):
        return queries().metrics(run_id, after, limit)


def register_trial_routes(app, runner, require_experiments):
    app.get("/api/agent")(runner.agent_state)
    app.post("/api/agent/run", status_code=202)(runner.agent_start)
    app.post("/api/agent/stop")(runner.agent_stop)

    @app.get("/api/trials")
    async def trial_history():
        return {"records": list(require_experiments().trials(50))}

    @app.get("/api/trials/{run_id}/scores")
    async def trial_scores(run_id: str, after: int = -1, limit: int = 100):
        if not 1 <= limit <= 1000 or not -1 <= after < 2**63:
            raise HTTPException(422, "评分分页参数无效")
        return require_experiments().queries.trial_scores(run_id, after, limit)
