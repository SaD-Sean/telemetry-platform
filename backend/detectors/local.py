import asyncio
from statistics import median

from backend.core import device_channels
from backend.detectors.models import DetectionOutcome
from backend.evaluation.adapter import channel_id


def local_predictions(rows, calibration, sensor, end_s, channels=None):
    """Reference detector using the first 20 received readings, without fault labels."""
    predictions = []
    for channel in channels or device_channels(sensor):
        key = channel["id"]
        baseline = [row["values"][key] for row in calibration if row["values"][key] is not None]
        if not baseline:
            continue
        center = median(baseline)
        threshold = max(channel.get("threshold", 0), 8 * 1.4826 * median(abs(v - center) for v in baseline))
        start = None
        for row in rows:
            value = row["values"][key]
            alarm = row["seq"] >= 20 and value is not None and abs(value - center) > threshold
            if alarm and start is None:
                start = row["t_s"]
            elif not alarm and start is not None:
                predictions.append(dict(channel=channel_id(sensor, key), start_s=start, end_s=row["t_s"]))
                start = None
        if start is not None:
            predictions.append(dict(channel=channel_id(sensor, key), start_s=start, end_s=end_s))
    return predictions


class LocalDetector:
    version = "startup-mad/v1"

    def __init__(self, store):
        self.store = store

    async def prepare(self, run_id, rates):
        pass

    def submit(self, sample):
        pass  # Samples already belong to the trial store; no duplicate buffer.

    async def read(self):
        return []

    async def finish(self, coverage, epoch):
        predictions = []
        for sensor, (sid, rate, count) in coverage.items():
            rows = self.store.read(sid, 0, count)
            if len(rows) != count:
                raise RuntimeError(f"{sensor} 缺少本地遥测")
            predictions.extend(await asyncio.to_thread(local_predictions, rows, rows[:20], sensor,
                                                        epoch + count / rate))
        return DetectionOutcome(predictions, {}, [])

    async def close(self):
        pass
