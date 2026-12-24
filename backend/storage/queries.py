"""Project-local, read-only experiment data. No access to the simulator or detector."""
import json

from fastapi import HTTPException

from backend.simulation.streams import public_sample

def page(rows, after, limit, render):
    items = rows[:limit]
    return dict(records=[render(row) for row in items], has_more=len(rows) > limit,
                next_cursor=items[-1]["cursor"] if items else after)


def scores_page(db, run_id, after, limit):
    rows = db.execute("""SELECT seq AS cursor,payload FROM trial_events WHERE run_id=? AND seq>?
                         AND json_extract(payload,'$.type')='score' ORDER BY seq LIMIT ?""",
                      (run_id, after, limit + 1)).fetchall()
    return page(rows, after, limit, lambda r: json.loads(r["payload"]))


class RunQueries:
    def __init__(self, db):
        self.db = db

    def trial_scores(self, run_id, after, limit):
        if not self.db.execute("SELECT 1 FROM trials WHERE id=?", (run_id,)).fetchone():
            raise HTTPException(404, "找不到实验轮次")
        return scores_page(self.db, run_id, after, limit)

    def lookup(self, run_id):
        db = self.db
        trial = db.execute("SELECT payload FROM trials WHERE id=?", (run_id,)).fetchone()
        if trial:
            return db, json.loads(trial["payload"])
        row = db.execute("SELECT * FROM sessions WHERE id=? AND use_local_detector=1", (run_id,)).fetchone()
        if not row:
            raise HTTPException(404, "当前实验下找不到该轮次")
        return db, dict(run_id=run_id, session_ids={row["sensor"]: run_id},
                        settings={row["sensor"]: json.loads(row["settings"])})

    def runs(self, offset, limit):
        db = self.db
        rows = db.execute("""SELECT id,created,payload,NULL AS sensor,NULL AS closed FROM trials
            UNION ALL SELECT id,epoch,NULL,sensor,closed FROM sessions WHERE use_local_detector=1
            ORDER BY 2 DESC,1 DESC LIMIT ? OFFSET ?""", (limit + 1, offset)).fetchall()
        items = []
        for row in rows[:limit]:
            if row["payload"]:
                trial = json.loads(row["payload"])
                items.append({key: trial.get(key) for key in
                              ("run_id", "created_s", "phase", "session_ids", "evaluation_id", "detector")})
            else:
                items.append(dict(run_id=row["id"], created_s=row["created"],
                                  phase="closed" if row["closed"] else "open",
                                  session_ids={row["sensor"]: row["id"]}))
        return dict(records=items, has_more=len(rows) > limit, next_offset=offset + len(items))

    def configurations(self, run_id):
        _, trial = self.lookup(run_id)
        return {key: trial.get(key) for key in
                ("run_id", "session_ids", "settings", "detector", "registration", "detector_version")}

    def samples(self, run_id, sensor, after, limit, truth):
        db, trial = self.lookup(run_id)
        ids = trial["session_ids"]
        if sensor and sensor not in ids:
            raise HTTPException(404, "本轮未采集该设备")
        selected = [ids[sensor]] if sensor else list(ids.values())
        rows = db.execute("""SELECT rowid AS cursor,payload FROM samples
            WHERE session_id IN (SELECT value FROM json_each(?)) AND rowid>?
            ORDER BY rowid LIMIT ?""", (json.dumps(selected), after, limit + 1)).fetchall()

        def render(row):
            item = json.loads(row["payload"])
            item["session_id"] = item["run_id"]
            item["run_id"] = run_id
            if truth:
                return {k: item.get(k) for k in ("run_id", "session_id", "sensor", "seq", "t_s",
                                                "is_anomaly", "faults")}
            return public_sample(item, labels=False)
        return page(rows, after, limit, render)

    def scores(self, run_id, after, limit):
        db, _ = self.lookup(run_id)
        return scores_page(db, run_id, after, limit)

    def detector_status(self, run_id, after, limit):
        db, _ = self.lookup(run_id)
        rows = db.execute("""SELECT seq AS cursor,payload FROM trial_events WHERE run_id=? AND seq>?
                         AND json_extract(payload,'$.type')='status' ORDER BY seq LIMIT ?""",
                          (run_id, after, limit + 1)).fetchall()
        return page(rows, after, limit, lambda r: json.loads(r["payload"]))

    def alerts(self, run_id, after, limit):
        db, trial = self.lookup(run_id)
        # Report order and array index give each finalized interval a stable cursor.
        rows = db.execute("""SELECT (r.rowid << 20) + p.key AS cursor,r.id,p.value
            FROM reports r, json_each(r.payload,'$.predictions') p
            WHERE r.session_id IN (SELECT value FROM json_each(?)) AND (r.rowid << 20) + p.key > ?
            ORDER BY cursor LIMIT ?""", (json.dumps(trial["session_ids"]), after, limit + 1)).fetchall()
        return page(rows, after, limit, lambda r: dict(json.loads(r["value"]), evaluation_id=r["id"]))

    def metrics(self, run_id, after, limit):
        db, trial = self.lookup(run_id)
        rows = db.execute("""SELECT rowid AS cursor,id,status,metrics,error,start_s,end_s FROM reports
            WHERE session_id IN (SELECT value FROM json_each(?)) AND rowid>? ORDER BY rowid LIMIT ?""",
                          (json.dumps(trial["session_ids"]), after, limit + 1)).fetchall()
        return dict(detector_metrics=trial.get("metrics"), **page(rows, after, limit, lambda r: dict(
            evaluation_id=r["id"], status=r["status"], start_s=r["start_s"], end_s=r["end_s"],
            error=r["error"], metrics=json.loads(r["metrics"]) if r["metrics"] else None)))
