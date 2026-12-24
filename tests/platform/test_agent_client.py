import pytest

from backend.detectors.websocket import alert_interval, trial_predictions


EPOCH = 1767225600.123456
SESSION = "0123456789abcdef0123456789abcdef"
FINAL = {"type": "metrics", "final": True, "scored_channel_points": 30}


def test_closed_before_opened_produces_one_half_open_prediction():
    alert = dict(type="alert", channel="gyroscope.x", execution_id="exec", source={"session_id": SESSION},
                 start="2026-01-01T00:00:00.323456Z")
    closed = dict(alert, kind="closed", end=alert["start"])
    predictions, metrics = trial_predictions([closed, dict(alert, kind="opened", end=None), FINAL], {"gyroscope": (SESSION, 10, 10)}, EPOCH)
    assert predictions == [dict(channel="gyroscope_x", start_s=EPOCH + .2, end_s=EPOCH + .3)]
    assert metrics == FINAL


def test_live_alerts_use_device_sampling_rate_and_session():
    coverage = {"battery": (SESSION, 2, 4)}
    opened = dict(kind="opened", channel="battery.soc", execution_id="exec",
                  start="2026-01-01T00:00:00.623456Z", end=None, source={"session_id": SESSION})
    key, interval = alert_interval(opened, coverage, EPOCH)
    assert interval == dict(channel="soc", start_s=EPOCH + .5, end_s=None)
    closed = dict(opened, kind="closed", end="2026-01-01T00:00:01.123456Z")
    assert alert_interval(closed, coverage, EPOCH) == (key, dict(interval, end_s=EPOCH + 1.5))
    with pytest.raises(ValueError, match="不属于本轮会话"):
        alert_interval(closed, {"battery": ("old", 2, 4)}, EPOCH)


def test_missing_final_metrics_cannot_be_scored_as_no_alerts():
    with pytest.raises(RuntimeError, match="最终性能指标"):
        trial_predictions([dict(FINAL, final=False)], {"gyroscope": (SESSION, 10, 10)}, EPOCH)
    assert trial_predictions([FINAL], {"gyroscope": (SESSION, 10, 10)}, EPOCH) == ([], FINAL)
