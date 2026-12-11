"""One live stream: decode → pose → analysis, with optional landmark recording."""

from __future__ import annotations

import gzip
import json
import time
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from . import exercises
from .analysis import Analyzer, FilterParams
from .pose import DEFAULT_CONFIDENCE, DEFAULT_MODEL, Pose, PoseEstimator

RECORDINGS_DIR = Path(__file__).resolve().parent.parent / "recordings"


def pose_to_json(pose: Pose | None) -> dict | None:
    if pose is None:
        return None
    return {
        "image": np.round(pose.image, 5).tolist(),
        "world": np.round(pose.world, 4).tolist(),
        "visibility": np.round(pose.visibility, 3).tolist(),
        "size": list(pose.size),
    }


def pose_from_json(d: dict | None) -> Pose | None:
    if d is None:
        return None
    return Pose(np.array(d["image"]), np.array(d["world"]), np.array(d["visibility"]), tuple(d["size"]))


class Recorder:
    """Writes raw (unfiltered) landmarks as JSON lines so analysis can be replayed with different parameters."""

    def __init__(self, path: Path, exercise: str, source: str = "live") -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._file = path.open("w")
        self._write({"type": "meta", "exercise": exercise, "source": source, "started": datetime.now().isoformat()})

    def write(self, t: float, pose: Pose | None, result: dict) -> None:
        self._write({
            "type": "frame",
            "t": round(t, 4),
            "pose": pose_to_json(pose),
            "reps": result["reps"],
            "events": [e["id"] for e in result["events"]],
        })

    def _write(self, obj: dict) -> None:
        self._file.write(json.dumps(obj) + "\n")

    def close(self) -> None:
        self._file.close()


def read_recording(path: Path) -> tuple[dict, list[tuple[float, Pose | None]]]:
    meta, frames = {}, []
    with (gzip.open(path, "rt") if path.suffix == ".gz" else path.open()) as f:
        for line in f:
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                # The last line of a recording still being written can be partial
                continue
            if obj["type"] == "meta":
                meta = obj
            else:
                frames.append((obj["t"], pose_from_json(obj["pose"])))
    return meta, frames


def replay(exercise: str, frames, params: FilterParams | None = None) -> list[dict]:
    analyzer = Analyzer(exercises.get(exercise), params)
    return [dict(analyzer.update(pose, t), t=t) for t, pose in frames]


class Session:
    def __init__(self, exercise: str, variant: str = DEFAULT_MODEL, confidence: float = DEFAULT_CONFIDENCE) -> None:
        self.exercise = exercises.get(exercise)
        self.estimator = PoseEstimator(variant, confidence)
        self.analyzer = Analyzer(self.exercise)
        self.recorder: Recorder | None = None

    def process(self, jpeg: bytes, ts_ms: float) -> dict:
        t0 = time.perf_counter()
        bgr = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        if bgr is None:
            return {"type": "error", "ts": ts_ms, "message": "could not decode frame"}
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        t1 = time.perf_counter()
        pose = self.estimator.detect(rgb, ts_ms)
        t2 = time.perf_counter()
        # Client capture time, not arrival time, so filters see the true frame spacing
        result = self.analyzer.update(pose, ts_ms / 1000)
        t3 = time.perf_counter()
        if self.recorder is not None:
            self.recorder.write(ts_ms / 1000, pose, result)
        result.update(
            type="frame",
            ts=ts_ms,
            size=[rgb.shape[1], rgb.shape[0]],
            recording=self.recorder is not None,
            timings={"decode": _ms(t1 - t0), "infer": _ms(t2 - t1), "analyze": _ms(t3 - t2)},
        )
        return result

    def set_recording(self, on: bool) -> str | None:
        if self.recorder is not None:
            self.recorder.close()
            self.recorder = None
        if on:
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            self.recorder = Recorder(RECORDINGS_DIR / f"{stamp}-{self.exercise.name}.jsonl", self.exercise.name)
            return str(self.recorder.path)
        return None

    def summary(self) -> dict:
        return self.analyzer.summary()

    def reset(self) -> None:
        self.analyzer = Analyzer(self.exercise)

    def close(self) -> None:
        self.set_recording(False)
        self.estimator.close()


def _ms(seconds: float) -> float:
    return round(seconds * 1000, 1)
