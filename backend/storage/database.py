"""SQLite storage for telemetry sessions, detector trials and evaluation reports."""

import asyncio
import json
import logging
from pathlib import Path
import sqlite3
import time
from uuid import uuid4

from backend.core import DEVICES, device_channels
from backend.evaluation.adapter import channel_id
from backend.evaluation.models import EPSILON_S, MAX_TRIAL_S, ReportCleared, ReportConflict
from backend.storage.queries import RunQueries


LOGGER = logging.getLogger(__name__)


class ExperimentStore:
    def __init__(self, directory: Path, esa_url: str, *, report_seconds=60, local_detector=True, esa_view_url=None):
        self.directory = directory.resolve()
        self.results = self.directory / "results"
        self.esa_url = esa_url.rstrip("/")
        self.esa_view_url = (esa_view_url or esa_url).rstrip("/")
        self.report_seconds = report_seconds
        self.local_detector = local_detector
        self.result_lock = asyncio.Lock()
        self.db = None

    @property
    def queries(self):
        return RunQueries(self.db)

    def open(self):
        self.results.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.directory / "telemetry.sqlite3", isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA synchronous=NORMAL;
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY, experiment_id TEXT NOT NULL, sensor TEXT NOT NULL,
                epoch REAL NOT NULL, rate INTEGER NOT NULL, settings TEXT NOT NULL,
                backend TEXT NOT NULL, closed INTEGER NOT NULL DEFAULT 0,
                next_seq INTEGER NOT NULL DEFAULT 0, use_local_detector INTEGER NOT NULL DEFAULT 1);
            CREATE TABLE IF NOT EXISTS session_channels (
                session_id TEXT PRIMARY KEY, channels TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS samples (
                session_id TEXT NOT NULL, seq INTEGER NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY (session_id, seq));
            CREATE TABLE IF NOT EXISTS reports (
                id TEXT PRIMARY KEY, session_id TEXT NOT NULL, report_id TEXT NOT NULL,
                start_s REAL NOT NULL, end_s REAL NOT NULL, submitted REAL NOT NULL,
                source TEXT NOT NULL, payload TEXT NOT NULL, status TEXT NOT NULL,
                error TEXT, metrics TEXT, UNIQUE(session_id, report_id));
            CREATE INDEX IF NOT EXISTS reports_status_idx ON reports(status, submitted);
            CREATE TABLE IF NOT EXISTS feedback_policy (
                id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS feedback_history (
                id TEXT PRIMARY KEY, kind TEXT NOT NULL, config_id TEXT NOT NULL, version TEXT NOT NULL,
                detector TEXT NOT NULL, run_id TEXT NOT NULL, evaluation_id TEXT NOT NULL,
                saved REAL NOT NULL, restored INTEGER NOT NULL, payload TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS feedback_version ON feedback_history(config_id,kind);
            CREATE TABLE IF NOT EXISTS report_errors (
                evaluation_id TEXT NOT NULL, failed_at REAL NOT NULL, status TEXT NOT NULL, message TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS cleared_reports (
                session_id TEXT NOT NULL, report_id TEXT NOT NULL, PRIMARY KEY (session_id, report_id));
            CREATE TABLE IF NOT EXISTS trials (id TEXT PRIMARY KEY, created REAL NOT NULL, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS trial_events (run_id TEXT NOT NULL, seq INTEGER NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY (run_id, seq));
            UPDATE trials SET payload=json_set(payload, '$.phase', 'interrupted', '$.error', '服务重启，运行未完成')
                WHERE json_extract(payload, '$.phase') IN ('preparing', 'sending', 'finishing');
            UPDATE sessions SET closed = 1 WHERE closed = 0;
            UPDATE reports SET status = 'waiting' WHERE status = 'scoring';
        """)
        if "use_local_detector" not in {column["name"] for column in self.db.execute("PRAGMA table_info(sessions)")}:
            self.db.execute("ALTER TABLE sessions ADD COLUMN use_local_detector INTEGER NOT NULL DEFAULT 1")

        # Older databases have no per-session metadata. Snapshot matching devices once.
        for sensor in DEVICES:
            self.db.execute("""INSERT OR IGNORE INTO session_channels
                SELECT id, ? FROM sessions WHERE sensor=? AND id NOT IN (SELECT session_id FROM session_channels)""",
                            (json.dumps(device_channels(sensor)), sensor))

    def has_pending_reports(self):
        return bool(self.db and self.db.execute(
            "SELECT 1 FROM reports WHERE status IN ('waiting', 'scoring') LIMIT 1"
        ).fetchone())

    def close(self):
        self.db.close()
        self.db = None

    def save_trial(self, trial):
        self.db.execute("INSERT INTO trials VALUES (?, ?, ?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
                        (trial["run_id"], trial["created_s"], json.dumps(trial, ensure_ascii=False, allow_nan=False)))

    def save_trial_events(self, run_id, batch, start=0):
        with self.db:
            self.db.execute("BEGIN")
            self.db.executemany("INSERT OR IGNORE INTO trial_events VALUES (?, ?, ?)", (
                (run_id, seq, json.dumps(event, ensure_ascii=False, allow_nan=False))
                for seq, event in enumerate(batch, start)))

    def trials(self, limit=1):
        for row in self.db.execute("SELECT payload FROM trials ORDER BY created DESC LIMIT ?", (limit,)):
            trial = json.loads(row["payload"])
            if evaluation_id := trial.get("evaluation_id"):
                try:
                    report = self.summary(evaluation_id)
                except KeyError:
                    trial.pop("evaluation_url", None)
                    trial.pop("score", None)
                else:
                    if report["status"] == "completed":
                        trial.update(phase="completed", score=report["metrics"], evaluation_url=report["url"], error=None)
                    elif report["status"] in {"failed", "incomplete"}:
                        trial.update(phase="failed", error=report["error"], evaluation_url=None, score=None)
            yield trial

    def register(self, sim, experiment_id, *, use_local_detector=True):
        self.db.execute("INSERT INTO sessions(id, experiment_id, sensor, epoch, rate, settings, backend, use_local_detector) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (sim.run_id, experiment_id, sim.settings.sensor, sim.epoch, sim.settings.sample_rate_hz,
                         sim.settings.model_dump_json(), sim.backend, use_local_detector))

        self.db.execute("INSERT INTO session_channels VALUES (?,?)",
                        (sim.run_id, json.dumps(device_channels(sim.settings.sensor))))

    def channels(self, run):
        saved = self.db.execute("SELECT channels FROM session_channels WHERE session_id=?", (run["id"],)).fetchone()
        if saved:
            return json.loads(saved[0])
        if run["sensor"] not in DEVICES:
            raise ValueError("旧会话缺少通道元数据，请连接原仿真服务后重试")
        return device_channels(run["sensor"])

    def end(self, session_id):
        self.db.execute("UPDATE sessions SET closed = 1 WHERE id = ?", (session_id,))

    def append(self, sample):
        self.db.execute("INSERT INTO samples VALUES (?, ?, ?)",
                        (sample["run_id"], sample["seq"], json.dumps(sample, separators=(",", ":"), allow_nan=False)))

    def session(self, session_id):
        row = self.db.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if row is None:
            raise KeyError("找不到该设备会话")
        return row

    def sample_count(self, session_id):
        return self.db.execute("SELECT COALESCE(MAX(seq) + 1, 0) FROM samples WHERE session_id = ?",
                               (session_id,)).fetchone()[0]

    def read(self, session_id, first, last):
        rows = self.db.execute("SELECT payload FROM samples WHERE session_id = ? AND seq >= ? AND seq < ? ORDER BY seq",
                               (session_id, first, last))
        return [json.loads(row[0]) for row in rows]

    def submit(self, report, source="external"):
        run = self.session(report.session_id)
        if self.db.execute("SELECT 1 FROM cleared_reports WHERE session_id=? AND report_id=?",
                           (report.session_id, report.report_id)).fetchone():
            raise ReportCleared("该检测报告已清理")
        if report.start_s < run["epoch"] - EPSILON_S:
            raise ValueError("报告窗口早于会话起点")
        ids = {channel_id(run["sensor"], ch["id"]) for ch in self.channels(run)}
        if any(alarm.channel not in ids for alarm in report.predictions):
            raise ValueError("预测包含未声明的通道")
        return self.enqueue(report, report.session_id, source)

    def submit_trial(self, report):
        if not 0 < report.end_s - report.start_s <= MAX_TRIAL_S:
            raise ValueError("整轮评估时长必须在 0–3600 秒内")
        runs = [self.session(sid) for sid in report.session_ids]
        if (len({run["sensor"] for run in runs}) != len(runs)
                or len({run["experiment_id"] for run in runs}) != 1
                or any(not run["closed"] or run["epoch"] != report.start_s for run in runs)):
            raise ValueError("整轮评估要求同一实验、同一起点的已结束设备会话")
        ids = {channel_id(run["sensor"], ch["id"]) for run in runs for ch in self.channels(run)}
        if any(p.channel not in ids or not report.start_s <= p.start_s < p.end_s <= report.end_s
               for p in report.predictions):
            raise ValueError("整轮评估的预测超出声明通道或窗口")
        return self.enqueue(report, report.session_ids[0], "agent_trial")

    def enqueue(self, report, sid, source):
        if self.db.execute("SELECT 1 FROM cleared_reports WHERE session_id=? AND report_id=?",
                           (sid, report.report_id)).fetchone():
            raise ReportCleared("该检测报告已清理")
        payload = report.model_dump_json()
        existing = self.db.execute("SELECT id, payload FROM reports WHERE session_id = ? AND report_id = ?",
                                   (sid, report.report_id)).fetchone()
        if existing:
            if existing["payload"] != payload:
                raise ReportConflict("同一个 report_id 已用于不同内容")
            return self.summary(existing["id"])
        evaluation_id = uuid4().hex
        self.db.execute("INSERT INTO reports(id, session_id, report_id, start_s, end_s, submitted, source, payload, status) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'waiting')",
                         (evaluation_id, sid, report.report_id, report.start_s, report.end_s, time.time(),
                         source, payload))
        return self.summary(evaluation_id)

    def public(self, row):
        result = {key: row[key] for key in ("id", "session_id", "report_id", "sensor", "start_s", "end_s",
                                              "status", "error", "source")}
        result["metrics"] = json.loads(row["metrics"]) if row["metrics"] else None
        payload = json.loads(row["payload"])
        result["prediction_count"] = len(payload["predictions"])
        result["detector_version"] = payload.get("detector_version")
        result["sensors"] = ([self.session(sid)["sensor"] for sid in payload["session_ids"]]
                             if result["source"] == "agent_trial" else [result["sensor"]])
        result["url"] = f"{self.esa_view_url}/?evaluation_id={row['id']}#curves" if row["status"] == "completed" else None
        return result

    def summary(self, evaluation_id):
        row = self.db.execute("SELECT r.*, s.sensor FROM reports r JOIN sessions s ON r.session_id=s.id WHERE r.id=?",
                              (evaluation_id,)).fetchone()
        if row is None:
            raise KeyError("找不到该评估记录")
        return self.public(row)

    def list(self, sensor=None):
        where, params = ("WHERE s.sensor=? OR (r.source='agent_trial' AND EXISTS "
                         "(SELECT 1 FROM json_each(r.payload, '$.session_ids') j JOIN sessions x ON x.id=j.value "
                         "WHERE x.sensor=?))", (sensor, sensor)) if sensor else ("", ())
        rows = self.db.execute(f"SELECT r.*, s.sensor FROM reports r JOIN sessions s ON r.session_id=s.id {where} "
                               "ORDER BY r.submitted DESC, r.rowid DESC LIMIT 50", params)
        return [self.public(row) for row in rows]

    def page(self, sensor=None, *, limit=50, offset=0, algorithm=None, start=None, end=None, before=None):
        filters, params = [], []
        if sensor:
            filters.append("(s.sensor=? OR (r.source='agent_trial' AND EXISTS "
                           "(SELECT 1 FROM json_each(r.payload, '$.session_ids') j JOIN sessions x ON x.id=j.value "
                           "WHERE x.sensor=?)))")
            params.extend([sensor, sensor])
        for clause, value in [("json_extract(r.payload, '$.detector_version') = ?", algorithm),
                              ("r.start_s >= ?", start), ("r.start_s < ?", end)]:
            if value is not None:
                filters.append(clause)
                params.append(value)
        if before is not None:
            anchor = self.db.execute("SELECT submitted, rowid FROM reports WHERE id=?", (before,)).fetchone()
            if anchor is None:
                raise KeyError("分页起点已不存在，请重新打开记录列表")
            filters.append("(r.submitted, r.rowid) < (?, ?)")
            params.extend(anchor)
        where = "WHERE " + " AND ".join(filters) if filters else ""
        rows = self.db.execute(f"SELECT r.*, s.sensor FROM reports r JOIN sessions s ON s.id=r.session_id {where} "
                               "ORDER BY r.submitted DESC, r.rowid DESC LIMIT ? OFFSET ?", [*params, limit, offset])
        return [self.public(row) for row in rows]

    def neighbors(self, evaluation_id):
        neighbors = {}
        for name, operator, order in (("previous", ">", "ASC"), ("next", "<", "DESC")):
            row = self.db.execute(
                f"SELECT id FROM reports WHERE (submitted, rowid) {operator} "
                "(SELECT submitted, rowid FROM reports WHERE id=?) "
                f"ORDER BY submitted {order}, rowid {order} LIMIT 1", (evaluation_id,)).fetchone()
            neighbors[name] = row["id"] if row else None
        return neighbors

    async def clear(self, config):
        where, params = ("WHERE start_s >= ? AND start_s < ?", (config.start_s, config.end_s)) if config.scope == "range" else ("", ())
        deleted = failed = 0
        async with self.result_lock:
            rows = self.db.execute(f"SELECT id, session_id, report_id FROM reports {where}", params).fetchall()
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                for row in rows:
                    eid = row["id"]
                    try:
                        (self.results / f"{eid}.tmp").unlink(missing_ok=True)
                        (self.results / f"{eid}.json").unlink(missing_ok=True)
                    except OSError:
                        failed += 1
                        LOGGER.exception("Could not remove evaluation archive %s", eid)
                        continue
                    self.db.execute("INSERT OR IGNORE INTO cleared_reports VALUES (?,?)", (row["session_id"], row["report_id"]))
                    self.db.execute("DELETE FROM report_errors WHERE evaluation_id=?", (eid,))
                    self.db.execute("DELETE FROM reports WHERE id=?", (eid,))
                    deleted += 1
        return {"deleted": deleted, "failed": failed}

    def retry(self, evaluation_id):
        result = self.summary(evaluation_id)
        if result["status"] in ("failed", "incomplete"):
            self.db.execute("UPDATE reports SET status='waiting', submitted=?, error=NULL WHERE id=?",
                            (time.time(), evaluation_id))
        return self.summary(evaluation_id)

    def mark_error(self, evaluation_id, status, error):
        message = str(error)[:500]
        updated = self.db.execute("UPDATE reports SET status=?, error=? WHERE id=?", (status, message, evaluation_id))
        if updated.rowcount:
            self.db.execute("INSERT INTO report_errors VALUES (?,?,?,?)", (evaluation_id, time.time(), status, message))

    def write_result(self, evaluation_id, detail):
        temp = self.results / f"{evaluation_id}.tmp"
        temp.write_text(json.dumps(detail, ensure_ascii=False, allow_nan=False), encoding="utf-8")
        temp.replace(self.results / f"{evaluation_id}.json")
