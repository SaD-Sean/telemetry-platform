"""FastAPI assembly and lifecycle for one experiment workspace."""

import asyncio
from contextlib import asynccontextmanager
import logging
from pathlib import Path

from fastapi import FastAPI, HTTPException

from backend.api.data import register_data_routes, register_trial_routes
from backend.api.evaluation import register_evaluation_routes
from backend.api import feedback, feedback_history
from backend.api.frontend import register_frontend
from backend.api.simulation import register_routes
from backend.core import DEFAULT_RUN_DIR, Settings
from backend.detectors.websocket import StreamTarget
from backend.evaluation.worker import Experiments
from backend.experiments import TrialRunner


LOGGER = logging.getLogger(__name__)


def create_app(settings: Settings | None = None, recordings: Path | None = None, *,
               experiments: Experiments | None = None, agent: StreamTarget | None = None,
               catalog_busy=lambda: False, offline=False, project_id: str | None = None, detector_config=None,
               resolve_algorithm=None, resolve_plan=None, resolve_system=None, reserve=lambda: None):
    folder = recordings if recordings is not None else DEFAULT_RUN_DIR / "recordings"
    runner = TrialRunner(
        settings, folder, experiments=experiments, agent=agent, catalog_busy=catalog_busy,
        detector_config=detector_config, resolve_algorithm=resolve_algorithm, resolve_plan=resolve_plan,
        resolve_system=resolve_system, reserve=reserve,
    )
    sessions = runner.sessions

    @asynccontextmanager
    async def lifespan(_app):
        try:
            if not offline:
                await runner.ensure_sessions()
        except HTTPException as exc:
            LOGGER.warning("Simulation offline: %s", exc.detail)
        evaluation_worker = None
        try:
            if experiments:
                experiments.open()
                evaluation_worker = asyncio.create_task(experiments.loop())
            yield
        finally:
            if runner.agent_active():
                runner.agent_job.cancel()
                await asyncio.gather(runner.agent_job, return_exceptions=True)
            tasks = [sim.task for sim in sessions.values() if sim.task is not None]
            for sim in sessions.values():
                try:
                    sim.stop()
                except OSError:
                    LOGGER.exception("Could not finalize recording for %s", sim.settings.sensor)
                finally:
                    sim.close_history()
            try:
                await asyncio.gather(*tasks, return_exceptions=True)
            finally:
                if evaluation_worker:
                    evaluation_worker.cancel()
                    await asyncio.gather(evaluation_worker, return_exceptions=True)
                    experiments.close()

    app = FastAPI(title="Spacecraft Telemetry Monitor", lifespan=lifespan)

    app.state.running = runner.running
    app.state.busy = lambda: runner.running() or bool(experiments and experiments.has_pending_reports())

    def require_experiments():
        if not experiments:
            raise HTTPException(503, "仿真评估服务未启用")
        return experiments

    feedback.register(app, project_id)
    feedback_history.register(app, project_id, require_experiments)
    register_frontend(app, project_id, offline)
    if not offline:
        register_trial_routes(app, runner, require_experiments)
        register_routes(app, runner)
    register_data_routes(app, require_experiments)
    register_evaluation_routes(app, experiments, require_experiments)
    return app


app = create_app()
