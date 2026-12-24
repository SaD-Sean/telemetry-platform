"""Control simulation sessions in a single workspace."""

from uuid import uuid4

from fastapi import HTTPException

from backend.core import settings_for
from backend.simulation.client import batch_start, perform
from backend.simulation.streams import public_sample
from backend.storage.recorder import CsvRecorder


class SimulationControl:
    def __init__(self, runner):
        self.runner = runner
        self.sessions = runner.sessions
        self.default_sensor = runner.settings.sensor if runner.settings else None
        self.files_on_disk = CsvRecorder(runner.folder)

    def session(self, sensor):
        if not self.sessions:
            raise HTTPException(503, "仿真服务暂不可用")
        key = sensor or (self.default_sensor if self.default_sensor in self.sessions else next(iter(self.sessions)))
        if key not in self.sessions:
            raise HTTPException(422, "未知仿真设备")
        return self.sessions[key]

    def active_files(self):
        return {sim.recorder.active_name for sim in self.sessions.values()} - {None}

    async def start(self, config, sensor):
        await self.runner.ensure_sessions()
        if sensor and config and "sensor" in config.model_fields_set and config.sensor != sensor:
            raise HTTPException(422, "请求中的设备不一致")
        sim = self.session(sensor or (config.sensor if config else None))
        if config is not None:
            config = settings_for(sim.settings.sensor, config)
        await self.runner.start_session(sim, config or sim.next_settings or sim.settings)
        if sensor is None:
            self.default_sensor = sim.settings.sensor
        return sim.snapshot()

    async def start_all(self):
        """Start idle/stopped devices and resume paused devices without restarting active runs."""
        await self.runner.ensure_sessions()
        experiment_id = uuid4().hex
        with batch_start() as gate:
            for sim in list(self.sessions.values()):
                if self.runner.agent_owns(sim.settings.sensor):
                    continue
                if sim.status == "paused":
                    perform(sim.resume)
                elif sim.status in ("idle", "stopped"):
                    await self.runner.start_session(sim, sim.next_settings or sim.settings, experiment_id, gate=gate)
        return {name: {"status": sim.status, "session_id": sim.run_id} for name, sim in self.sessions.items()}

    async def restart_all(self):
        errors = {}
        await self.runner.ensure_sessions()
        experiment_id = uuid4().hex
        with batch_start() as gate:
            for name, sim in list(self.sessions.items()):
                try:
                    await self.runner.start_session(sim, sim.next_settings or sim.settings, experiment_id, gate=gate)
                except HTTPException as exc:
                    errors[name] = exc.detail
        return {"devices": {name: sim.snapshot() for name, sim in self.sessions.items()}, "errors": errors}

    def control_all(self, action):
        eligible = {"pause": ("running",), "resume": ("paused",), "stop": ("running", "paused")}[action]
        errors = {}
        for name, sim in self.sessions.items():
            if self.runner.agent_owns(name) and action != "stop":
                continue
            if sim.status not in eligible:
                continue
            try:
                perform({"pause": sim.pause, "resume": sim.resume, "stop": sim.stop}[action])
            except HTTPException as exc:
                errors[name] = exc.detail
        return {"devices": {name: sim.snapshot() for name, sim in self.sessions.items()}, "errors": errors}

    def control(self, action, sensor):
        sim = self.session(sensor)
        if self.runner.agent_owns(sim.settings.sensor):
            if action != "stop" or not self.runner.sending():
                raise HTTPException(409, "Agent 仿真期间可结束整个任务并评分")
            self.runner.stop_agent_devices()
        else:
            perform({"pause": sim.pause, "resume": sim.resume, "stop": sim.stop}[action])
        return sim.snapshot()

    async def fault(self, spec, sensor):
        sim = self.session(sensor)
        return {"run_id": sim.run_id, **(await sim.manual(spec))}

    def history(self, run_id, start_s, end_s, labels, sensor):
        sim = self.session(sensor) if sensor else next((s for s in self.sessions.values() if s.run_id == run_id), None)
        if sim is None or run_id != sim.run_id:
            raise HTTPException(404, "本次运行的历史已切换")
        if end_s < start_s or end_s - start_s > 420:
            raise HTTPException(422, "单次历史查询区间不能超过 420 秒")
        return {"run_id": run_id, "samples": [public_sample(row, labels)
                                                for row in sim.playback(start_s, end_s)]}

    def recording(self, enabled, sensor):
        sim = self.session(sensor)
        perform(sim.selective_recording, enabled)
        return sim.snapshot()

    def files(self, sensor):
        active = self.active_files()
        return {"files": [name for name in self.files_on_disk.available()
                          if name not in active and (sensor is None or name.startswith(f"{sensor}-"))]}

    def download(self, filename):
        path = None if filename in self.active_files() else self.files_on_disk.download_path(filename)
        if path is None:
            raise HTTPException(404, "文件不存在或仍在录制")
        return path
