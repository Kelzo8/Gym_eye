"""Exercise registry: one JSON file per exercise in the project's exercises/ folder.

Files are re-read whenever the folder changes, so a file copied in from another machine
(or edited by hand) is picked up without restarting the server.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from .model import NAME, Context, Exercise, ExerciseError, Rule, parse

EXERCISES_DIR = Path(__file__).resolve().parent.parent.parent / "exercises"

_loaded: dict[str, Exercise] = {}
_broken: dict[str, list[str]] = {}  # file name -> problems, for files that failed to load
_signature: tuple = ()


def _refresh() -> None:
    global _signature
    files = sorted(EXERCISES_DIR.glob("*.json"))
    signature = (str(EXERCISES_DIR), *((p.name, p.stat().st_mtime_ns) for p in files))
    if signature == _signature:
        return
    _loaded.clear()
    _broken.clear()
    for path in files:
        try:
            exercise = parse(json.loads(path.read_text()))
        except json.JSONDecodeError as err:
            _broken[path.name] = [f"not valid JSON: {err}"]
            continue
        except ExerciseError as err:
            _broken[path.name] = err.errors
            continue
        if path.stem != exercise.name:
            _broken[path.name] = [f"file name must match its name: {exercise.name}.json"]
            continue
        _loaded[exercise.name] = exercise
    _signature = signature


def all_exercises() -> dict[str, Exercise]:
    _refresh()
    return dict(_loaded)


def broken_files() -> dict[str, list[str]]:
    _refresh()
    return dict(_broken)


def get(name: str) -> Exercise:
    _refresh()
    try:
        return _loaded[name]
    except KeyError:
        raise KeyError(f"unknown exercise {name!r}; available: {', '.join(_loaded)}") from None


def save(data: object, replacing: str | None = None) -> Exercise:
    """Validates and writes an exercise. `replacing` is the name being edited, None for a new exercise."""
    exercise = parse(data)
    _refresh()
    if exercise.name != replacing and (exercise.name in _loaded or _path(exercise.name).exists()):
        raise ExerciseError([f"name: an exercise called \"{exercise.name}\" already exists"])
    EXERCISES_DIR.mkdir(exist_ok=True)
    tmp = _path(exercise.name).with_suffix(".json.tmp")
    tmp.write_text(json.dumps(exercise.to_dict(), indent=2, ensure_ascii=False) + "\n")
    os.replace(tmp, _path(exercise.name))
    if replacing and replacing != exercise.name:
        _path(replacing).unlink(missing_ok=True)
    _refresh()
    return exercise


def delete(name: str) -> bool:
    if not NAME.match(name):
        return False
    path = _path(name)
    if not path.exists():
        return False
    path.unlink()
    _refresh()
    return True


def _path(name: str) -> Path:
    return EXERCISES_DIR / f"{name}.json"


__all__ = ["EXERCISES_DIR", "Context", "Exercise", "ExerciseError", "Rule", "all_exercises", "broken_files",
           "delete", "get", "parse", "save"]
