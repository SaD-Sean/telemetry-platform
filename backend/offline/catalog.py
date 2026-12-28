import asyncio
import json
import os
import shutil
import time
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException

from .official import assess, SCHEME
from .protocol import Preempted


class Library:
    def __init__(self, root):
        self.root = root / "datasets"
        self.inbox = Path(os.getenv("DATASET_INBOX", root / "dataset-inbox")).resolve()
        self.jobs = {}
        self.assess_lock = asyncio.Lock()
        self.import_lock = asyncio.Lock()

    def open(self, db):
        self.db = db
        db.executescript("""
            CREATE TABLE IF NOT EXISTS dataset_versions(
                id TEXT PRIMARY KEY, name TEXT, version TEXT, info TEXT, UNIQUE(name,version));
            CREATE TABLE IF NOT EXISTS offline_bindings(
                project TEXT PRIMARY KEY, dataset TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS offline_runs(
                id TEXT PRIMARY KEY, project TEXT, created REAL, state TEXT, payload TEXT);
            CREATE TABLE IF NOT EXISTS offline_initializations(
                id TEXT PRIMARY KEY, project TEXT, system TEXT, created REAL, state TEXT, payload TEXT);
            CREATE TABLE IF NOT EXISTS offline_evaluations(
                run TEXT PRIMARY KEY, project TEXT, state TEXT, error TEXT);
            UPDATE offline_evaluations SET state='failed', error='评估中断，可重试' WHERE state='running';
            CREATE TABLE IF NOT EXISTS offline_settings(
                project TEXT PRIMARY KEY, evaluator TEXT NOT NULL, recommended TEXT);
            CREATE TABLE IF NOT EXISTS offline_versions(
                id TEXT PRIMARY KEY, project TEXT, parent TEXT, parameters TEXT, origin TEXT);
            CREATE TABLE IF NOT EXISTS offline_feedback(
                id TEXT PRIMARY KEY, project TEXT, run TEXT, channel TEXT, created REAL, payload TEXT);
            UPDATE offline_initializations SET state='interrupted' WHERE state='running';
            UPDATE offline_runs SET state='interrupted' WHERE state='running';
        """)

    def info(self, key):
        row = self.db.execute("SELECT info FROM dataset_versions WHERE id=?", (key,)).fetchone()
        if not row:
            raise HTTPException(404, "数据集版本不存在")
        return json.loads(row[0])

    def binding(self, pid):
        row = self.db.execute("SELECT dataset FROM offline_bindings WHERE project=?", (pid,)).fetchone()
        return self.info(row[0]) if row else None

    def scheme(self, pid):
        row = self.db.execute("SELECT evaluator FROM offline_settings WHERE project=?", (pid,)).fetchone()
        return json.loads(row[0]) if row else SCHEME

    def forget(self, pid):
        for table in ("offline_settings","offline_evaluations","offline_versions","offline_feedback"):
            self.db.execute(f"DELETE FROM {table} WHERE project=?", (pid,))
        self.db.execute("DELETE FROM offline_bindings WHERE project=?", (pid,))
        self.db.execute("DELETE FROM offline_initializations WHERE project=?", (pid,))
        self.db.execute("DELETE FROM offline_runs WHERE project=?", (pid,))

    def publish(self, directory, info, index):
        key = uuid4().hex
        info.update(id=key, imported=time.time())
        existing = self.db.execute(
            "SELECT info FROM dataset_versions WHERE name=? AND version=?", (info["name"], info["version"])
        ).fetchone()
        if existing:
            saved = json.loads(existing[0])
            if saved["dataset_digest"] == info["dataset_digest"]:
                return saved
            raise HTTPException(409, "该名称和版本已有不同内容，请修改版本号")
        (directory / "index.json").write_text(json.dumps(index, ensure_ascii=False, allow_nan=False), "utf-8")
        directory.rename(self.root / key)
        try:
            self.db.execute(
                "INSERT INTO dataset_versions VALUES(?,?,?,?)",
                (key, info["name"], info["version"], json.dumps(info)),
            )
        except Exception:
            (self.root / key).rename(directory)
            raise
        return info

    def delete(self, key):
        self.info(key)
        if self.db.execute("SELECT 1 FROM offline_bindings WHERE dataset=?", (key,)).fetchone():
            raise HTTPException(409, "已有实验引用这个版本，请保留数据")
        trash = self.root / (".deleted-" + key)
        try:
            (self.root / key).rename(trash)
        except OSError as exc:
            raise HTTPException(409, "无法移除数据集副本，请检查存储目录") from exc
        try:
            self.db.execute("DELETE FROM dataset_versions WHERE id=?", (key,))
        except Exception:
            trash.rename(self.root / key)
            raise
        return trash

    def history(self, pid):
        runs = []
        for row in self.db.execute(
            "SELECT r.*,e.state AS evaluation_state,e.error AS evaluation_error FROM offline_runs r LEFT JOIN offline_evaluations e ON e.run=r.id WHERE r.project=? ORDER BY r.created DESC", (pid,)
        ):
            data = json.loads(row["payload"])
            active = self.jobs.get(pid)
            if row["state"] == "running" and active:
                data.update(active[0].progress)
            runs.append(dict(**data, state=row["state"], evaluation_state=row["evaluation_state"], evaluation_error=row["evaluation_error"]))
        return runs

    def initialization(self, pid, system):
        row = self.db.execute(
            "SELECT * FROM offline_initializations WHERE project=? AND system=? ORDER BY created DESC LIMIT 1",
            (pid, system),
        ).fetchone()
        if row:
            data = json.loads(row["payload"])
            if row["state"] == "running" and pid in self.jobs:
                data.update(self.jobs[pid][0].progress)
            return dict(**data, state=row["state"])

    def start(self, pid, folder, output, window, *, job=None, metadata=None, archive=None):
        from .runner import LocalJob

        if pid in self.jobs:
            raise HTTPException(409, "已存在运行中的离线任务")
        job = job or LocalJob()
        metadata = metadata or {"detector": "startup-mad/v1"}
        run = dict(id=uuid4().hex, created=time.time(), **metadata, **window.model_dump())
        job.id = run["id"]
        if not archive:
            run.update(dataset_version_id=folder.name, evaluator=self.scheme(pid))
        for field in ("start_ns", "end_ns"):
            run[field] = str(run[field])
        output.mkdir(exist_ok=True)
        params = (run["id"], pid, run["created"], json.dumps(run))
        if archive:
            self.db.execute(
                "INSERT INTO offline_initializations (id,project,created,payload,system,state) VALUES(?,?,?,?,?,'running')",
                (*params, run["system_id"]),
            )
        else:
            self.db.execute("INSERT INTO offline_runs VALUES(?,?,?,'running',?)", params)

        async def work():
            dest = output / run["id"]
            state = "failed"
            try:
                result = await asyncio.to_thread(job.execute, folder, dest, window)
                if job.stop.is_set():
                    state = "cancelled"
                else:
                    if archive:
                        run["config_id"] = archive(result)
                    else:
                        run["thresholds"] = result
                    state = "completed"
            except Preempted as exc:
                state = "interrupted"
                run["error"] = str(exc)
            except Exception as exc:
                if job.stop.is_set():
                    state = "cancelled"
                else:
                    run["error"] = (
                        str(exc.detail if isinstance(exc, HTTPException) else exc)[:360] or "检测失败"
                    )
            finally:
                try:
                    if not archive and state != "completed":
                        await asyncio.to_thread(shutil.rmtree, dest, True)
                    run.update(job.progress)
                    run["finished"] = time.time()
                    run["elapsed"] = run["finished"] - run["created"]
                    run["span_ns"] = str(window.end_ns - window.start_ns)
                    ms = run.get("compute_ms")
                    if ms:
                        run["samples_per_second"] = run["processed"] * 1000 / ms
                        run["realtime_factor"] = int(run["span_ns"]) / 1000000 / ms
                    table = "offline_initializations" if archive else "offline_runs"
                    self.db.execute(
                        f"UPDATE {table} SET state=?, payload=? WHERE id=?",
                        (state, json.dumps(run), run["id"]),
                    )
                    if not archive and state == "completed":
                        try:
                            index = await asyncio.to_thread(lambda: json.loads((folder / "index.json").read_text()))
                            await assess(self,pid,dest,run,index,self.binding(pid).get("labels_complete"))
                        except HTTPException:
                            pass  # assess already persisted the error for retry
                        except Exception as exc:
                            self.db.execute("INSERT OR REPLACE INTO offline_evaluations VALUES(?,?,?,?)",
                                            (run["id"],pid,"failed",str(exc)[:220]))
                finally:
                    self.jobs.pop(pid, None)

        self.jobs[pid] = job, asyncio.create_task(work())
        return {"id": run["id"]}

    async def shutdown(self):
        jobs = list(self.jobs.values())
        for job, _ in jobs:
            job.stop.set()
        await asyncio.gather(*(task for _, task in jobs))
