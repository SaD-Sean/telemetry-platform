"""Schedule evaluation and score finalized windows."""

import asyncio
from datetime import datetime, timezone
import json
import logging
from math import ceil
import sqlite3
import time

from fastapi import HTTPException

from backend.detectors.local import local_predictions
from backend.evaluation.adapter import channel_id, export_evaluation, score_http
from backend.evaluation.models import (
    AgentTrialReport,
    DetectionReport,
    EPSILON_S,
    IncompleteWindow,
    ReportCleared,
)
from backend.storage.database import ExperimentStore


LOGGER = logging.getLogger(__name__)


class Experiments(ExperimentStore):
    def generate_local_reports(self):
        if not self.local_detector:
            return
        runs = self.db.execute("SELECT s.*, (SELECT COALESCE(MAX(seq)+1,0) FROM samples WHERE session_id=s.id) AS n "
                               "FROM sessions s WHERE use_local_detector=1 AND (closed=0 OR EXISTS "
                               "(SELECT 1 FROM samples WHERE session_id=s.id AND seq>=s.next_seq))").fetchall()
        for run in runs:
            sid, first, count = run["id"], run["next_seq"], run["n"]
            end = first + self.report_seconds * run["rate"]
            if count <= first or (count < end and not run["closed"]):
                continue
            end = min(end, count)
            start_s = run["epoch"] + first / run["rate"]
            def readings(a, b):
                return [{k: sample[k] for k in ("seq", "t_s", "values")} for sample in self.read(sid, a, b)]

            calibration = readings(0, 20)
            while True:
                rows = readings(first, end)
                end_s = run["epoch"] + end / run["rate"]
                alarms = local_predictions(rows, calibration, run["sensor"], end_s, self.channels(run))
                if len(alarms) <= 1900:
                    break
                end = first + (end - first) // 2
            report = DetectionReport(session_id=sid, report_id=f"local-{first}-{end}", start_s=start_s, end_s=end_s,
                                     predictions=alarms, received_samples=len(rows), detector_version="startup-mad/v1")
            try:
                self.submit(report, source="local")
            except ReportCleared:
                pass
            self.db.execute("UPDATE sessions SET next_seq=? WHERE id=?", (end, sid))

    def assessment(self, run, report, evaluation_id):
        rate, origin = run["rate"], run["epoch"]
        first = max(0, ceil((report.start_s - origin - EPSILON_S) * rate))
        last = ceil((report.end_s - origin - EPSILON_S) * rate)
        rows = self.read(run["id"], max(0, first - 1), last)
        observed = [row for row in rows if row["seq"] >= first]
        if not observed or len(observed) != last - first:
            raise IncompleteWindow("该区间没有完整的遥测样本")
        if report.received_samples is not None and report.received_samples != len(observed):
            raise IncompleteWindow(f"检测器收到 {report.received_samples} 帧，仿真已记录 {len(observed)} 帧")
        header, truth, injections = export_evaluation(rows, rate, self.channels(run))
        header["window"] = dict(start_s=report.start_s, end_s=report.end_s)
        clipped = []
        for item in truth:
            a, b = max(item["start_s"], report.start_s), min(item["end_s"], report.end_s)
            if a < b:
                clipped.append(dict(item, start_s=a, end_s=b))
        payload = dict(header, truth=clipped, predictions=[p.model_dump() for p in report.predictions])
        settings = json.loads(run["settings"])
        return {
            "id": evaluation_id, "sensor": run["sensor"],
            "manifest": dict(experiment_id=run["experiment_id"], run_id=run["id"], episode_id=report.report_id,
                             settings=settings, seed=settings.get("seed"), simulator=run["backend"],
                             schema_version=header["schema_version"], created_at=datetime.now(timezone.utc).isoformat()),
            "request": payload, "injections": injections, "sample_count": len(observed),
            "telemetry": [dict(t_s=row["t_s"], seq=row["seq"], values={channel_id(run["sensor"], k): v
                          for k, v in row["values"].items()}) for row in observed],
        }

    def trial_assessment(self, report, evaluation_id):
        channels, truth, injections, telemetry, devices = [], [], [], [], {}
        experiment_id = None
        for sid in report.session_ids:
            run = self.session(sid)
            experiment_id = run["experiment_id"]
            sensor, rate = run["sensor"], run["rate"]
            count = ceil((report.end_s - run["epoch"] - EPSILON_S) * rate)
            rows = self.read(sid, 0, count)
            if not count or len(rows) != count:
                raise IncompleteWindow(f"{sensor} 在评分窗口缺少遥测")
            header, observed, log = export_evaluation(rows, rate, self.channels(run))
            devices[sensor] = dict(session_id=sid, settings=json.loads(run["settings"]), simulator=run["backend"])
            channels.extend(header["channels"])
            # Fault IDs are local to a simulated device. Preserve the event grouping per device.
            truth.extend(dict(item, event_id=f"{sensor}:{item['event_id']}", end_s=min(item["end_s"], report.end_s))
                         for item in observed)
            injections.extend(dict(item, event_id=f"{sensor}:{item['event_id']}") for item in log)
            telemetry.extend(dict(t_s=row["t_s"], seq=row["seq"], values={channel_id(sensor, k): v
                                  for k, v in row["values"].items()}) for row in rows)
        return dict(id=evaluation_id, sensor=next(iter(devices)) if len(devices) == 1 else "多设备",
                    manifest=dict(experiment_id=experiment_id, episode_id=report.report_id,
                                  run_id=report.session_ids[0], schema_version="0.1", devices=devices,
                                  simulator="Agent 整轮仿真", created_at=datetime.now(timezone.utc).isoformat()),
                    request=dict(schema_version="0.1", time_unit="unix_s", run_id=report.session_ids[0],
                                 window=dict(start_s=report.start_s, end_s=report.end_s), channels=channels,
                                 truth=truth, predictions=[p.model_dump() for p in report.predictions]),
                    injections=injections, telemetry=telemetry, sample_count=len(telemetry),
                    monitor_metrics=report.monitor_metrics)

    async def process_reports(self):
        for row in self.db.execute("SELECT * FROM reports WHERE status='waiting' ORDER BY submitted LIMIT 50").fetchall():
            if not self.db.execute("SELECT 1 FROM reports WHERE id=? AND status='waiting'", (row["id"],)).fetchone():
                continue
            run = self.session(row["session_id"])
            count = self.sample_count(run["id"])
            covered_end = run["epoch"] + count / run["rate"]
            if row["end_s"] > covered_end + EPSILON_S:
                if run["closed"] or time.time() - row["submitted"] > 20:
                    self.mark_error(row["id"], "incomplete", "尚未收到覆盖报告结束时间的遥测")
                continue
            self.db.execute("UPDATE reports SET status='scoring' WHERE id=?", (row["id"],))
            try:
                if row["source"] == "agent_trial":
                    report = AgentTrialReport.model_validate_json(row["payload"])
                    detail = self.trial_assessment(report, row["id"])
                else:
                    report = DetectionReport.model_validate_json(row["payload"])
                    detail = self.assessment(run, report, row["id"])
                detail["manifest"]["detector"] = dict(source=row["source"], version=report.detector_version)
                detail["result"] = await asyncio.to_thread(score_http, self.esa_url, detail["request"])
                detail["manifest"]["evaluation_protocol"] = detail["result"].get("config", {}).get("evaluation_protocol")
                async with self.result_lock:
                    if not self.db.execute("SELECT 1 FROM reports WHERE id=?", (row["id"],)).fetchone():
                        continue
                    await asyncio.to_thread(self.write_result, row["id"], detail)
                    self.db.execute("UPDATE reports SET status='completed', metrics=? WHERE id=?",
                                    (json.dumps(detail["result"]["metrics"]), row["id"]))
            except IncompleteWindow as exc:
                self.mark_error(row["id"], "incomplete", exc)
            except (OSError, ValueError, KeyError) as exc:
                self.mark_error(row["id"], "failed", f"ESA 评分失败：{exc}")

    async def loop(self):
        while True:
            try:
                self.generate_local_reports()
                await self.process_reports()
            except (ValueError, sqlite3.Error):
                LOGGER.exception("Evaluation worker failed during report scheduling")
            await asyncio.sleep(.35)


def evaluation_page(experiments, *, sensor, limit, offset, algorithm, start, end, before, navigation, current_id):
    local = bool(experiments and experiments.local_detector)
    if not 1 <= limit <= 100 or offset < 0:
        raise HTTPException(422, "评估记录分页参数无效")
    try:
        records = experiments.page(sensor, limit=limit + 1, offset=offset, algorithm=algorithm,
                                   start=start, end=end, before=before) if experiments else []
    except KeyError as exc:
        raise HTTPException(404, exc.args[0]) from exc
    visible = records[:limit]
    response = {"enabled": experiments is not None, "local_detector": local,
                "report_seconds": experiments.report_seconds if local else None,
                "records": visible, "has_more": len(records) > limit}
    if navigation:
        current = next((row for row in visible if row["id"] == current_id), None)
        if current is None and current_id and experiments:
            try:
                current = experiments.summary(current_id)
            except KeyError:
                pass
        current = current or next((row for row in visible if row["url"]), None) or next(iter(visible), None)
        response.update(current=current, neighbors=experiments.neighbors(current["id"]) if current else {})
    return response
