"""Schema, migration and persistence scoped to one project and deployment."""
import json
import sqlite3
import time
from uuid import uuid4
from contextlib import closing

from fastapi import HTTPException


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS experiment_configs(
            project_id TEXT NOT NULL, id TEXT NOT NULL, system_id TEXT NOT NULL, version TEXT NOT NULL,
            source TEXT NOT NULL, note TEXT NOT NULL, format TEXT NOT NULL, content TEXT NOT NULL,
            sha256 TEXT NOT NULL, created REAL NOT NULL, selected REAL,
            PRIMARY KEY(project_id,id), UNIQUE(project_id,system_id,version));
        CREATE TRIGGER IF NOT EXISTS delete_experiment_configs AFTER DELETE ON projects
        BEGIN DELETE FROM experiment_configs WHERE project_id=OLD.id; END;
    """)
    # Retain prior archives unchanged. Clone only versions actually referenced by a project.
    for row in db.execute("""SELECT id,detector FROM projects WHERE json_extract(detector,'$.adapter')='system'
                             AND json_extract(detector,'$.system_id') IS NULL""").fetchall():
        d = json.loads(row["detector"])
        old = db.execute("SELECT * FROM system_configs WHERE id=?", (d["config_id"],)).fetchone()
        if old:
            d["system_id"] = old["system_id"]
            db.execute("""INSERT OR IGNORE INTO experiment_configs SELECT ?,id,system_id,version,
                          source,note,format,content,sha256,created,? FROM system_configs WHERE id=?""",
                       (row["id"], time.time(), old["id"]))
            db.execute("UPDATE projects SET detector=? WHERE id=?", (json.dumps(d), row["id"]))


def config(db, project, system, key):
    row = db.execute("SELECT * FROM experiment_configs WHERE project_id=? AND system_id=? AND id=?",
                     (project, system, key)).fetchone()
    if not row:
        raise HTTPException(404, "该实验的当前算法下没有此版本")
    return dict(row)


def last_selected(db, project, system):
    row = db.execute("""SELECT id FROM experiment_configs WHERE project_id=? AND system_id=?
                        AND selected IS NOT NULL ORDER BY selected DESC LIMIT 1""",
                     (project, system)).fetchone()
    return row["id"] if row else None


def latest_reports(catalog, project):
    latest = {}
    path = catalog.store_path(project) / "telemetry.sqlite3"
    if not path.is_file():
        return latest
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if {"trials", "reports"} <= tables:
            for key, created, eid, metrics in db.execute("""
                SELECT json_extract(t.payload,'$.detector.config_id'),t.created,r.id,r.metrics
                FROM trials t JOIN reports r ON r.id=json_extract(t.payload,'$.evaluation_id')
                WHERE json_extract(t.payload,'$.detector.adapter')='system' AND r.status='completed'
                ORDER BY t.created DESC"""):
                if key not in latest:
                    latest[key] = dict(created=created, evaluation_id=eid, metrics=json.loads(metrics or "{}"))
    return latest


def summaries(db, project, system):
    return db.execute("""SELECT id,version,source,note,format,sha256,created,selected
        FROM experiment_configs WHERE project_id=? AND system_id=? ORDER BY rowid DESC""",
        (project, system)).fetchall()


def _select(db, project, detector, key):
    db.execute("UPDATE experiment_configs SET selected=? WHERE project_id=? AND system_id=? AND id=?",
               (time.time(), project, detector.system_id, key))
    updated = detector.model_copy(update={"config_id": key})
    db.execute("UPDATE projects SET detector=? WHERE id=?", (updated.model_dump_json(), project))


def insert(db, project, detector, item, digest):
    key = uuid4().hex
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""INSERT INTO experiment_configs
                (project_id,id,system_id,version,source,note,format,content,sha256,created,selected)
                VALUES (:project,:id,:system_id,:version,:source,:note,:format,:content,:sha256,:created,NULL)""",
                dict(item.model_dump(), id=key, project=project, sha256=digest, created=time.time()))
            if not detector.config_id:
                _select(db, project, detector, key)
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409, "本实验已存档此版本号") from exc
    return config(db, project, detector.system_id, key)


def activate(db, project, detector, key):
    with db:
        db.execute("BEGIN IMMEDIATE")
        config(db, project, detector.system_id, key)
        _select(db, project, detector, key)
