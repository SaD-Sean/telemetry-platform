import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from backend.offline.review import Segments, review


def test_coalescing_and_bounded_segments():
    pieces = Segments(2)
    pieces.append(np.arange(3), np.array([False, True, True]))
    pieces.append(np.arange(3, 10), np.array([True, False, True, True, False, True, True]))
    assert pieces.count == 3
    assert pieces.items == [["1", "3"], ["5", "6"]]


def test_review_uses_scored_samples_and_explicit_normal_labels(tmp_path):
    pq.write_table(pa.table(dict(
        timestamp=range(12),
        score=[None, 2., 3., 1., 0., None, 3., 1., 1., 2., 2., 0.],
        alarm=[False, True, True, False, False, None, True, True, True, True, True, False],
    )), tmp_path / "x.parquet", row_group_size=3)

    def event(key, category, ranges, channel="x"):
        return dict(event_id=key, category=category, spans=[
            dict(channel_id=channel, start_time=str(a), end_time=str(b)) for a, b in ranges
        ])

    index = dict(events=[
        event("a", "anomaly", [(1, 2), (2, 3)]),
        event("b", "anomaly", [(4, 4)]),
        event("c", "anomaly", [(5, 5)]),
        event("n", "normal", [(6, 6)]),
        event("r", "rare_event", [(7, 7)]),
        event("g", "communication_gap", [(8, 8)], None),
    ])
    run = dict(id="demo", channels=["x"], start_ns="0", end_ns="12")
    channel = review(tmp_path, run, index, False)["channels"]["x"]
    assert [(e["valid"], e["covered"]) for e in channel["events"]] == [(3, 2), (1, 0), (0, 0)]
    assert channel["intervals"]["false"] == [["6", "6"]]
    assert channel["intervals"]["hit"] == [["1", "2"]]
    assert channel["intervals"]["uncovered"] == [["3", "4"]]
    assert channel["intervals"]["unknown"] == [["7", "10"]]
    complete = review(tmp_path, run, index, True)["channels"]["x"]
    assert complete["intervals"]["false"] == [["6", "6"], ["9", "10"]]
    assert complete["intervals"]["unknown"] == [["7", "8"]]
