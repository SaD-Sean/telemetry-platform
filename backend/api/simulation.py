"""Simulation endpoints registered once per experiment workspace."""

from typing import Literal

from fastapi import Query, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel

from backend.core import DEVICES, FaultRequest, SensorName, Settings
from backend.simulation.control import SimulationControl
from backend.simulation.streams import telemetry


class RecordingRequest(BaseModel):
    enabled: bool


def register_routes(app, runner):
    control_service = SimulationControl(runner)

    @app.get("/api/state")
    async def state(sensor: SensorName | None = None):
        return control_service.session(sensor).snapshot()

    @app.get("/api/sessions")
    async def states():
        return JSONResponse({name: {"status": sim.status, "recording": sim.recorder.active_name,
                                    "run_id": sim.run_id} for name, sim in runner.sessions.items()},
                            headers={"Cache-Control": "no-store"})

    @app.get("/api/devices")
    async def devices():
        await runner.ensure_sessions(refresh=True)
        return DEVICES

    @app.post("/api/run")
    async def start(config: Settings | None = None, sensor: SensorName | None = None):
        return await control_service.start(config, sensor)

    @app.post("/api/run/all")
    async def start_all():
        """Start idle/stopped devices and resume paused devices without restarting active runs."""
        return await control_service.start_all()

    @app.post("/api/run/restart-all")
    async def restart_all():
        return await control_service.restart_all()

    @app.post("/api/run/all/{action}")
    async def control_all(action: Literal["pause", "resume", "stop"]):
        return control_service.control_all(action)

    @app.post("/api/run/{action}")
    async def control(action: Literal["pause", "resume", "stop"], sensor: SensorName | None = None):
        return control_service.control(action, sensor)

    @app.post("/api/faults", status_code=201)
    async def fault(spec: FaultRequest, sensor: SensorName | None = None):
        return await control_service.fault(spec, sensor)

    @app.get("/api/stream")
    async def stream(request: Request, history: bool = False, labels: bool = True, sensor: SensorName | None = None):
        return StreamingResponse(telemetry(control_service.session(sensor), request.headers.get("last-event-id"), history, labels),
                                 media_type="text/event-stream", headers={"Cache-Control": "no-cache, no-transform",
                                                                          "X-Accel-Buffering": "no"})

    @app.get("/api/history")
    async def history(run_id: str, start_s: float = Query(ge=0, allow_inf_nan=False),
                      end_s: float = Query(ge=0, allow_inf_nan=False), labels: bool = True,
                      sensor: SensorName | None = None):
        return JSONResponse(control_service.history(run_id, start_s, end_s, labels, sensor))

    @app.post("/api/recording")
    async def recording(command: RecordingRequest, sensor: SensorName | None = None):
        return control_service.recording(command.enabled, sensor)

    @app.get("/api/recordings")
    async def files(sensor: SensorName | None = None):
        return control_service.files(sensor)

    @app.get("/api/recordings/{filename}")
    async def download(filename: str):
        path = control_service.download(filename)
        return FileResponse(path, filename=filename, media_type="text/csv")
