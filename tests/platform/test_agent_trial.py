import asyncio
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from backend.core import Settings
from backend.evaluation.worker import Experiments
from backend.evaluation.models import AgentTrialReport, DetectionReport


def test_half_hour_two_device_trial_scores_one_full_window(tmp_path, monkeypatch):
    store = Experiments(tmp_path, "http://esa.example")
    epoch, duration = 1767225600.125, 1800
    gyro, accel = "1" * 32, "2" * 32
    store.open()
    try:
        for sensor, sid, rate in [("gyroscope", gyro, 1), ("accelerometer", accel, 2)]:
            sim = SimpleNamespace(run_id=sid, epoch=epoch, backend="test",
                                  settings=Settings(sensor=sensor, sample_rate_hz=rate))
            store.register(sim, "same-trial", use_local_detector=False)
            fault = dict(id="f1", channels=["x"], kind="offset", source="manual", amplitude=1,
                         start_s=epoch + 299, end_s=epoch + 302, effective=True)
            store.db.execute("BEGIN")
            for seq in range(duration * rate):
                t_s = epoch + seq / rate
                active = [fault] if sensor == "gyroscope" and fault["start_s"] <= t_s < fault["end_s"] else []
                store.append(dict(run_id=sid, sensor=sensor, seq=seq, t_s=t_s,
                                  values=dict(x=0, y=0, z=0), faults=active))
            store.db.commit()
            store.end(sid)

        window = dict(start_s=epoch, end_s=epoch + duration)
        with pytest.raises(ValueError, match="不超过 300"):
            DetectionReport(session_id=gyro, report_id="external", predictions=[], **window)

        def score(_url, payload):
            assert payload["window"] == window
            assert {row["id"] for row in payload["channels"]} == {
                f"{sensor}_{axis}" for sensor in ("gyroscope", "accelerometer") for axis in "xyz"}
            assert [(row["start_s"], row["end_s"]) for row in payload["truth"]] == [(epoch + 299, epoch + 302)]
            assert payload["predictions"] == [prediction]
            return {"metrics": {"f0_5": 1.0}}

        scorer = Mock(side_effect=score)
        monkeypatch.setattr("backend.evaluation.worker.score_http", scorer)
        prediction = dict(channel="gyroscope_x", start_s=epoch + 299, end_s=epoch + 302)
        record = store.submit_trial(AgentTrialReport(report_id="agent-trial", session_ids=[gyro, accel],
                                    detector_version="smed/1", monitor_metrics={"cpu_percent": 3.0},
                                    predictions=[prediction], **window))
        store.generate_local_reports()
        asyncio.run(store.process_reports())
        scorer.assert_called_once()
        assert store.summary(record["id"])["metrics"] == {"f0_5": 1.0}
        assert [item["id"] for item in store.list("accelerometer")] == [record["id"]]
        saved = json.loads((store.results / f"{record['id']}.json").read_text(encoding="utf-8"))
        assert saved["sample_count"] == 5400
        assert saved["monitor_metrics"] == {"cpu_percent": 3.0}
    finally:
        store.close()
