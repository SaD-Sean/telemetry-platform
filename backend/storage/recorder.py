"""Live playback history and optional persistent CSV recordings."""

import csv
from datetime import datetime, timedelta
import json
from pathlib import Path
import re
import sqlite3


FILENAME = re.compile(r"[A-Za-z0-9_-]+-\d{8}_\d{6}\.csv", re.ASCII)
UNIT_SUFFIX = {"rad/s": "rad_s", "m/s²": "mps2", "nT": "nT", "V": "V", "A": "A", "%": "pct", "W": "W"}


class CsvRecorder:
    def __init__(self, folder: Path):
        self.folder = folder
        self.active_name = None
        self._file = None
        self._writer = None

    def start(self, sensor: str, channels: tuple[str, ...], unit: str, units: dict[str, str]) -> str:
        if self.active_name is not None:
            raise ValueError("已有录制正在进行")
        self.folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().replace(microsecond=0)
        while True:
            name = f"{sensor}-{stamp:%Y%m%d_%H%M%S}.csv"
            if not FILENAME.fullmatch(name):
                raise ValueError("传感器名称只能包含英文字母、数字、短横线或下划线")
            try:
                file = (self.folder / name).open("x", encoding="utf-8-sig", newline="")
                break
            except FileExistsError:
                stamp += timedelta(seconds=1)
        self.channels = channels
        columns = [f"{ch}_{UNIT_SUFFIX[units[ch]]}" if units[ch] in UNIT_SUFFIX else ch for ch in channels]
        writer = csv.writer(file)
        try:
            writer.writerow(["run_id", "seq", "t_s", "sensor", "unit", *columns,
                             "is_anomaly", "faults_json", "detected_axes_json", "context_json"])
        except OSError:
            file.close()
            raise
        self._file, self._writer, self.active_name = file, writer, name
        return name

    def write(self, sample: dict):
        if self._writer is None:
            return
        self._writer.writerow([sample["run_id"], sample["seq"], sample["t_s"], sample["sensor"], sample["unit"],
                               *[sample["values"][ch] for ch in self.channels], int(sample["is_anomaly"]),
                               json.dumps(sample["faults"], separators=(",", ":")),
                               json.dumps(sample["detected_axes"], separators=(",", ":")),
                               json.dumps(sample["context"], separators=(",", ":"))])

    def stop(self) -> str | None:
        name = self.active_name
        if self._file is not None:
            try:
                self._file.close()
            finally:
                self._file = self._writer = self.active_name = None
        return name

    def available(self) -> list[str]:
        return sorted((path.name for path in self.folder.glob("*.csv")
                       if FILENAME.fullmatch(path.name) and path.name != self.active_name and path.is_file()),
                      reverse=True)

    def download_path(self, filename: str) -> Path | None:
        if not FILENAME.fullmatch(filename) or filename == self.active_name:
            return None
        path = self.folder / filename
        return path if path.is_file() and not path.is_symlink() else None


class RunHistory:
    """Temporary indexed storage for playback of the current run."""

    def __init__(self):
        # SQLite removes this temporary database automatically when it is closed.
        self._db = sqlite3.connect("")
        self._db.execute("PRAGMA temp_store = FILE")
        self._db.execute("CREATE TABLE samples (seq INTEGER PRIMARY KEY, payload TEXT NOT NULL)")

    def append(self, sample: dict):
        seq = sample["seq"]
        self._db.execute("INSERT INTO samples VALUES (?, ?)",
                         (seq, json.dumps(sample, separators=(",", ":"))))
        if seq % 256 == 255:
            self._db.commit()

    def read(self, first_seq: int, last_seq: int) -> list[dict]:
        rows = self._db.execute("SELECT payload FROM samples WHERE seq BETWEEN ? AND ? ORDER BY seq",
                                (first_seq, last_seq))
        return [json.loads(payload) for (payload,) in rows]

    def close(self):
        self._db.close()
