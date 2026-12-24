import asyncio
import logging
from time import time
from uuid import uuid4

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from backend.core import DEVICES, SensorName, Settings, default_sensor, settings_for
from backend.detectors.local import LocalDetector
from backend.detectors.models import DetectorConfig
from backend.detectors.websocket import StreamDetector, alert_interval
from backend.evaluation.models import AgentTrialReport, MAX_TRIAL_S
from backend.simulation.client import batch_start, create_sessions, discover, perform, validate_settings
from backend.simulation.streams import board_sample


LOGGER = logging.getLogger(__name__)


class AgentEpisode(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sensors: list[SensorName] = Field(default_factory=lambda: [default_sensor()], min_length=1)
    duration: int = Field(default=60, strict=True, ge=1, le=MAX_TRIAL_S)
    settings: Settings | None = None


class TrialRunner:
    """Own the simulation sessions and the active detector trial of one project."""

    def __init__(self, settings, folder, *, experiments, agent, catalog_busy, detector_config,
                 resolve_algorithm, resolve_plan, resolve_system, reserve):
        self.settings = settings
        self.folder = folder
        self.experiments = experiments
        self.agent = agent
        self.catalog_busy = catalog_busy
        self.detector_config = detector_config
        self.resolve_algorithm = resolve_algorithm
        self.resolve_plan = resolve_plan
        self.resolve_system = resolve_system
        self.reserve = reserve
        self.agent_status = None
        self.agent_job = None
        self.active_detector = None
        self.agent_send_error = None
        self.live_alerts = {}
        self.sessions = {}
        self.descriptors = {}

    def running(self):
        return self.agent_active() or any(
            sim.starting or sim.status in {"running", "paused"} for sim in self.sessions.values()
        )

    def sending(self):
        return self.agent_status is not None and self.agent_status["phase"] == "sending"

    def agent_active(self):
        return self.agent_job is not None and not self.agent_job.done()

    def agent_owns(self, sensor):
        return self.agent_active() and sensor in self.agent_status["sensors"]

    def publish(self, row):
        if self.experiments:
            self.experiments.append(row)
        if self.active_detector is not None and row["run_id"] == self.agent_status["session_ids"].get(row["sensor"]):
            if self.agent_send_error is None:
                try:
                    self.active_detector.submit(board_sample(row))
                except (OSError, ValueError) as exc:
                    self.agent_send_error = exc

    async def ensure_sessions(self, refresh=False):
        if not DEVICES or refresh:
            await discover(lambda: not self.catalog_busy() and not self.running())
        if self.descriptors == DEVICES:
            return
        # Replace only changed devices. Preserve other sessions and playback buffers.
        for name in list(self.sessions):
            if self.descriptors.get(name) != DEVICES.get(name):
                self.sessions.pop(name).close_history()
        self.sessions.update(create_sessions(
            self.settings, self.folder,
            sample_sink=self.publish if self.experiments else None,
            run_closed=self.experiments.end if self.experiments else None,
            names=[name for name in DEVICES if name not in self.sessions],
        ))
        self.descriptors.clear()
        self.descriptors.update(DEVICES)

    async def start_session(self, sim, config, experiment_id=None, *, for_agent=False, epoch=None, gate=None):
        if self.agent_owns(sim.settings.sensor) and not for_agent:
            raise HTTPException(409, "该设备正在进行 Agent 仿真")
        if not for_agent:
            config = await asyncio.to_thread(validate_settings, config)
            if self.descriptors != DEVICES or self.sessions.get(config.sensor) is not sim or self.agent_owns(config.sensor):
                raise HTTPException(409, "设备或任务已变化，请刷新后重试")
        self.reserve()
        previous_settings = sim.next_settings or sim.settings
        await sim.start(config, epoch=epoch, gate=gate)
        sim.next_settings = previous_settings if for_agent else None
        if self.experiments:
            try:
                self.experiments.register(sim, experiment_id or uuid4().hex, use_local_detector=not for_agent)
            except Exception:
                sim.stop()
                raise

    def show_agent_result(self, result):
        if result.get("type") == "score":
            self.agent_status["score_count"] = self.agent_status.get("score_count", 0) + 1
            self.agent_status.setdefault("latest_scores", {})[result["channel"]] = result
        elif result.get("type") == "metrics":
            latest = self.agent_status.get("metrics") or {}
            if (not latest or result.get("final") is True or not latest.get("final") and
                    str(result.get("recorded_at", "")) >= str(latest.get("recorded_at", ""))):
                self.agent_status["metrics"] = result
        elif result.get("type") == "alert":
            try:
                coverage = {sensor: (sid, self.sessions[sensor].settings.sample_rate_hz, self.sessions[sensor].seq)
                            for sensor, sid in self.agent_status["session_ids"].items()}
                key, interval = alert_interval(result, coverage, self.agent_status["started_s"])
            except (KeyError, TypeError, ValueError, OverflowError):
                # The final scoring path still validates every original result.
                return
            if interval["end_s"] is not None or key not in self.live_alerts:
                self.live_alerts[key] = (result, interval)
            self.agent_status["alert_count"] = len(self.live_alerts)
            self.agent_status["latest_alert"] = self.live_alerts[key][0]

    async def run_agent(self, config, configs, detector):
        selected = {sensor: self.sessions[sensor] for sensor in configs}
        run_id = self.agent_status["run_id"]
        event_count = 0

        async def watch():
            nonlocal event_count
            while True:
                try:
                    batch = await detector.read()
                    if batch:
                        self.experiments.save_trial_events(run_id, batch, event_count)
                        event_count += len(batch)
                    for result in batch:
                        self.show_agent_result(result)
                    self.agent_status.pop("live_error", None)
                except (RuntimeError, OSError, ValueError, KeyError) as exc:
                    self.agent_status["live_error"] = str(exc)[:200]
                await asyncio.sleep(1)

        watcher = None
        try:
            rates = {sensor: settings.sample_rate_hz for sensor, settings in configs.items()}
            await detector.prepare(run_id, rates)
            self.active_detector, self.agent_send_error = detector, None
            epoch = time()
            with batch_start() as gate:
                for sensor, sim in selected.items():
                    await self.start_session(sim, configs[sensor], f"telemetry-{run_id}", for_agent=True, epoch=epoch, gate=gate)
                    self.agent_status["session_ids"][sensor] = sim.run_id
            self.agent_status.update(phase="sending", started_s=epoch)
            self.experiments.save_trial(self.agent_status)
            watcher = asyncio.create_task(watch())
            async with asyncio.timeout(config.duration + 25):
                while any(sim.status == "running" for sim in selected.values()) and self.agent_send_error is None:
                    if any(sim.error for sim in selected.values()):
                        break
                    await asyncio.sleep(.1)
            if self.agent_send_error is not None:
                raise RuntimeError(f"发送遥测失败：{self.agent_send_error}")
            if problem := next((sim.error for sim in selected.values() if sim.error), None):
                raise RuntimeError(problem)
            counts = {sensor: sim.seq for sensor, sim in selected.items()}
            if not all(counts.values()):
                raise RuntimeError("有设备未产生遥测，无法评分")
            self.agent_status.update(phase="finishing", samples=sum(counts.values()), device_samples=counts)
            self.active_detector = None
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)
            self.experiments.save_trial(self.agent_status)
            coverage = {sensor: (sim.run_id, rates[sensor], counts[sensor]) for sensor, sim in selected.items()}
            outcome = await detector.finish(coverage, epoch)
            predictions, metrics = outcome.predictions, outcome.metrics
            if outcome.events:
                self.experiments.save_trial_events(run_id, outcome.events, outcome.event_offset)
            for result in outcome.events[event_count - outcome.event_offset:]:
                self.show_agent_result(result)
            final_intervals = {}
            # Early stop can occur between two different device sample ticks.
            end = epoch + min(counts[sensor] / rates[sensor] for sensor in selected)
            predictions = [dict(item, end_s=min(item["end_s"], end)) for item in predictions if item["start_s"] < end]
            for sensor in selected:
                prefix = sensor + "_"
                final_intervals[sensor] = [dict(item, channel=item["channel"][len(prefix):]) for item in predictions
                                           if item["channel"].startswith(prefix)]
            report = AgentTrialReport(session_ids=list(self.agent_status["session_ids"].values()),
                                      report_id=f"trial-{run_id}", start_s=epoch, end_s=end,
                                      predictions=predictions, detector_version=detector.version,
                                      monitor_metrics=metrics)
            record = self.experiments.submit_trial(report)
            self.agent_status.pop("live_error", None)
            self.agent_status.update(phase="scoring", evaluation_id=record["id"], prediction_count=len(predictions),
                                evaluated_seconds=end - epoch, prediction_intervals=final_intervals,
                                detector_version=detector.version, metrics=metrics or None)
            self.experiments.save_trial(self.agent_status)
            async with asyncio.timeout(35):
                while record["status"] not in {"completed", "incomplete", "failed"}:
                    await asyncio.sleep(.25)
                    record = self.experiments.summary(record["id"])
            if record["status"] != "completed":
                raise RuntimeError(record["error"])
            self.agent_status.update(phase="completed", evaluation_url=record["url"], score=record["metrics"])
        except asyncio.CancelledError:
            if self.agent_status["phase"] != "scoring":
                self.agent_status.update(phase="interrupted", error="服务停止，运行未完成")
            raise
        except Exception as exc:
            LOGGER.exception("Agent episode failed (run %s)", run_id)
            self.agent_status.update(phase="failed", error=(str(getattr(exc, "detail", None) or exc)
                                                      or "等待仿真或评分超时")[:500])
        finally:
            self.active_detector = None
            if watcher is not None:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)
            for sensor, sim in selected.items():
                if self.agent_status["session_ids"].get(sensor) == sim.run_id and sim.status in {"running", "paused"}:
                    try:
                        sim.stop()
                    except OSError:
                        LOGGER.exception("Could not stop Agent trial simulation")
            try:
                await detector.close()
            except (RuntimeError, OSError, ValueError, KeyError):
                LOGGER.warning("Could not close detector for trial %s", run_id, exc_info=True)
            finally:
                self.experiments.save_trial(self.agent_status)

    def current_detector(self):
        if self.detector_config is not None:
            return self.detector_config()
        return DetectorConfig(adapter="agent", algorithm="smed") if self.agent else None

    def detector_target(self, configured):
        if configured and configured.adapter == "system":
            return self.resolve_system(configured)
        if configured and configured.adapter == "scheme":
            return self.resolve_plan(configured.algorithm)
        if configured and configured.adapter == "agent" and self.resolve_algorithm:
            return self.resolve_algorithm(configured.algorithm)
        return self.agent, None

    async def agent_state(self):
        episode = dict(self.agent_status) if self.agent_active() else next(self.experiments.trials(), None) if self.experiments else None
        if episode:
            # Live polling only needs the version metadata. The archive retains the original text.
            if "configuration" in episode.get("registration", {}):
                reg = episode["registration"]
                meta = {k: v for k, v in reg["configuration"].items() if k != "content"}
                episode["registration"] = dict(reg, configuration=meta)
            intervals = {}
            for (_, sensor, _, _), (_, interval) in self.live_alerts.items():
                intervals.setdefault(sensor, []).append(interval)
            episode.setdefault("prediction_intervals", intervals)
            if episode["phase"] == "sending":
                episode["samples"] = sum(self.sessions[sensor].seq for sensor in episode["sensors"])
        configured = self.current_detector()
        enabled = bool(configured and self.experiments and (
            configured.adapter == "local" or self.detector_target(configured)[0] is not None))
        return JSONResponse({"enabled": enabled or self.agent_active(), "active": self.agent_active(),
                              "detector": configured.model_dump() if configured else None,
                              "episode": episode}, headers={"Cache-Control": "no-store"})

    async def agent_start(self, config: AgentEpisode):
        configured = self.current_detector()
        if configured and configured.adapter == "system" and not configured.config_id:
            raise HTTPException(409, "请在本实验的配置版本页面读取或导入初始配置")
        client, registration = self.detector_target(configured)
        if not configured or self.experiments is None or (configured.adapter != "local" and client is None):
            raise HTTPException(503, "检测器不可用，请检查项目设置和服务启动参数")
        await self.ensure_sessions()
        if any(sensor not in self.sessions for sensor in config.sensors):
            raise HTTPException(422, "仿真服务未提供所选设备")
        if len(set(config.sensors)) != len(config.sensors) or config.settings and config.settings.sensor not in config.sensors:
            raise HTTPException(422, "设备列表或运行设置不匹配")
        if self.agent_active() or any(self.sessions[sensor].starting or self.sessions[sensor].status in {"running", "paused"} for sensor in config.sensors):
            raise HTTPException(409, "已有 Agent 仿真或所选设备正在运行，请先停止")
        configs = {}
        for sensor in config.sensors:
            sim = self.sessions[sensor]
            base = (settings_for(sensor, config.settings) if config.settings and config.settings.sensor == sensor
                    else sim.next_settings or sim.settings)
            try:
                configs[sensor] = Settings.model_validate({**base.model_dump(), "episode_seconds": config.duration})
            except ValueError as exc:
                raise HTTPException(422, f"{sensor} 运行设置有误：{exc}") from exc
        selected_devices = {name: self.sessions[name] for name in configs}
        for sensor, params in configs.items():
            configs[sensor] = await asyncio.to_thread(validate_settings, params)
        if self.descriptors != DEVICES or any(self.sessions.get(k) is not v for k, v in selected_devices.items()):
            raise HTTPException(409, "设备已变化，请刷新后重试")
        if self.agent_active() or any(self.sessions[s].starting or self.sessions[s].status in {"running", "paused"} for s in configs):
            raise HTTPException(409, "设备正在运行")
        self.reserve()
        if configured.adapter == "local":
            detector = LocalDetector(self.experiments)
        else:
            detector = StreamDetector(client, configured)
        if configured.adapter == "system":
            detector.system = registration
        if configured.adapter == "scheme":
            plan = registration["scheme"]
            sensors = {key.split(".")[0] for key in plan["channels"]}
            if set(config.sensors) != sensors:
                raise HTTPException(422, "请勾选方案对应的全部设备：" + "、".join(DEVICES.get(k, {}).get("label", k) for k in sorted(sensors)))
            detector.scheme = plan
        self.live_alerts.clear()
        self.agent_status = dict(run_id=uuid4().hex, created_s=time(), detector=configured.model_dump(),
                            phase="preparing", sensors=config.sensors, session_ids={}, duration=config.duration,
                            settings={sensor: setting.model_dump() for sensor, setting in configs.items()},
                            samples=0, target_samples=sum(item.sample_rate_hz for item in configs.values()) * config.duration)
        if isinstance(detector, StreamDetector):
            self.agent_status.update(websocket_url=client.url, score_count=0, latest_scores={})
            if registration:
                self.agent_status["registration"] = dict(registration, transport="websocket", control_url=client.url)
        self.experiments.save_trial(self.agent_status)
        self.agent_job = asyncio.create_task(self.run_agent(config, configs, detector))
        response = await self.agent_state()
        response.status_code = 202
        return response

    async def agent_stop(self, run_id: str | None = None):
        if not self.agent_active() or self.agent_status["phase"] != "sending":
            raise HTTPException(409, "当前没有正在发送的 Agent 联调")
        if run_id is not None and run_id != self.agent_status["run_id"]:
            raise HTTPException(409, "当前任务已变化，请刷新后再操作")
        self.stop_agent_devices()
        return await self.agent_state()

    def stop_agent_devices(self):
        for sensor in self.agent_status["sensors"]:
            if self.sessions[sensor].status == "running":
                perform(self.sessions[sensor].stop)
