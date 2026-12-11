"""Saved recordings: listing, and replaying them through the current analysis for the viewer."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from . import exercises
from .analysis import Analyzer
from .session import RECORDINGS_DIR, read_recording

NAME = re.compile(r"^[\w.-]+\.jsonl$")


def recording_path(name: str) -> Path | None:
    """The file for a recording name, or None if the name isn't a plain file in the recordings folder."""
    if not NAME.match(name):
        return None
    path = RECORDINGS_DIR / name
    return path if path.is_file() else None


def list_recordings() -> list[dict]:
    paths = sorted(RECORDINGS_DIR.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    listing = []
    for p in paths:
        try:
            listing.append(_summary(p.name, p.stat().st_mtime))
        except (KeyError, ValueError) as err:
            # e.g. an exercise that has since been removed; skip rather than break the whole list
            print(f"skipping recording {p.name}: {err}")
    return listing


def recording_detail(name: str) -> dict | None:
    path = recording_path(name)
    return None if path is None else _detail(name, path.stat().st_mtime)


def delete_recording(name: str) -> bool:
    path = recording_path(name)
    if path is None:
        return False
    path.unlink()
    return True


# Keyed on modification time, so a recording still being written is re-read
@lru_cache(maxsize=64)
def _summary(name: str, mtime: float) -> dict:
    detail = _detail(name, mtime)
    return {key: detail[key] for key in ("name", "exercise", "label", "started", "duration", "frames", "summary")}


@lru_cache(maxsize=4)
def _detail(name: str, mtime: float) -> dict:
    meta, frames = read_recording(RECORDINGS_DIR / name)
    exercise = exercises.get(meta["exercise"])
    analyzer = Analyzer(exercise)
    results = [analyzer.update(pose, t) for t, pose in frames]
    t0 = frames[0][0] if frames else 0.0
    size = next((pose.size for _, pose in frames if pose is not None), (16, 9))
    return {
        "name": name,
        "exercise": exercise.name,
        "label": exercise.label,
        "signal": exercise.signal,
        "started": meta.get("started"),
        "duration": round(frames[-1][0] - t0, 2) if frames else 0.0,
        "frames": len(frames),
        "size": list(size),
        "summary": analyzer.summary(),
        "timeline": [_frame(t - t0, r) for (t, _), r in zip(frames, results)],
    }


def _frame(t: float, r: dict) -> dict:
    signal = r.get("signal") or {}
    return {
        "t": round(t, 3),
        "phase": r["phase"],
        "reps": r["reps"],
        "events": r["events"],
        "landmarks": r["landmarks"],
        "visibility": r.get("visibility"),
        "side": r.get("side"),
        "active": r["active"],
        "highlight": r["highlight"],
        "setup": r["setup"]["messages"],
        "limited": r["setup"].get("limited"),
        "value": signal.get("value"),
        "raw": signal.get("raw"),
        "value_3d": signal.get("value_3d"),
    }
