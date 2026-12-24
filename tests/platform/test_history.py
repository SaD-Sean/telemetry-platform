import json

import pytest
from fastapi import HTTPException

from backend.api.feedback_history import save
from backend.storage.database import ExperimentStore


def test_history(tmp_path):
    store = ExperimentStore(tmp_path, "")
    store.open()
    trial = dict(detector={"config_id": "c"}, detector_version="smed/1",
                 registration={"configuration": {"id": "c", "version": "V1"}},
                 session_ids={"sensor": "s"}, evaluation_id="e")
    store.db.execute("INSERT INTO trials VALUES('r',0,?)", (json.dumps(trial),))
    store.db.execute("INSERT INTO reports VALUES('e','s','a',0,1,0,'','','completed',NULL,NULL)")
    body = dict(project="p", run="r", evaluation="e", config="c", version="V1", detector="smed/1",
                kind="deepseek", payload={"job": {"status": "done"}}, restored=True)
    assert save(store, "p", body)["created"]
    store.close()
    store.open()
    assert not save(store, "p", body)["created"]
    for field in ("project", "config", "version", "evaluation", "detector"):
        with pytest.raises(HTTPException):
            save(store, "p", {**body, field: "wrong"})
    assert store.db.execute("SELECT count(*) FROM feedback_history").fetchone()[0] == 1
    store.close()
