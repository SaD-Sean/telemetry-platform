from fastapi import HTTPException

from backend.core import SensorName
from backend.evaluation.models import (
    DetectionReport,
    EvaluationCleanup,
    LocalDetectorWindow,
    ReportCleared,
    ReportConflict,
)
from backend.evaluation.worker import evaluation_page


def register_evaluation_routes(app, experiments, require_experiments):
    @app.post("/api/detection/reports", status_code=202)
    async def submit_report(report: DetectionReport):
        store = require_experiments()
        try:
            return store.submit(report)
        except KeyError as exc:
            raise HTTPException(404, exc.args[0]) from exc
        except ReportConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except ReportCleared as exc:
            raise HTTPException(410, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/api/evaluations")
    async def evaluations(sensor: SensorName | None = None, limit: int = 50, offset: int = 0,
                           algorithm: str | None = None, start: float | None = None, end: float | None = None,
                           before: str | None = None, navigation: bool = False, current_id: str | None = None):
        return evaluation_page(
            experiments, sensor=sensor, limit=limit, offset=offset, algorithm=algorithm, start=start,
            end=end, before=before, navigation=navigation, current_id=current_id,
        )

    @app.post("/api/evaluations/window")
    async def set_evaluation_window(config: LocalDetectorWindow):
        store = require_experiments()
        if not store.local_detector:
            raise HTTPException(409, "窗口由外部检测器提交的报告决定")
        store.report_seconds = config.report_seconds
        return config

    @app.post("/api/evaluations/clear")
    async def clear_evaluations(config: EvaluationCleanup):
        return await require_experiments().clear(config)

    @app.get("/api/evaluations/{evaluation_id}")
    async def evaluation(evaluation_id: str):
        try:
            return require_experiments().summary(evaluation_id)
        except KeyError as exc:
            raise HTTPException(404, exc.args[0]) from exc

    @app.post("/api/evaluations/{evaluation_id}/retry")
    async def retry_evaluation(evaluation_id: str):
        try:
            return require_experiments().retry(evaluation_id)
        except KeyError as exc:
            raise HTTPException(404, exc.args[0]) from exc
