import json

import pytest

from gymeye import exercises
from gymeye.exercises import Context, ExerciseError, parse
from gymeye.reps import Phase


SHIPPED = exercises.EXERCISES_DIR


def _squat_data():
    return json.loads((SHIPPED / "squat.json").read_text())


def test_shipped_files_round_trip():
    for name in ("squat", "pushup"):
        data = json.loads((SHIPPED / f"{name}.json").read_text())
        assert parse(data).to_dict() == data


def test_errors_name_every_problem():
    data = _squat_data()
    data["reps"]["signal"] = "elbow"
    data["rules"][0]["feature"] = "nonsense"
    data["rules"][1]["above"] = "high"
    data["rules"].append({"id": "x", "message": "m", "feature": "knee_angle", "above": 1, "below": 2})
    with pytest.raises(ExerciseError) as err:
        parse(data)
    text = "\n".join(err.value.errors)
    assert "reps.signal" in text
    assert "rules[0].feature" in text
    assert "rules[1].above: must be a number" in text
    assert "rules[5]: give exactly one" in text


def test_after_rep_rules_only_use_rep_stats():
    data = _squat_data()
    data["rules"][3]["feature"] = "knee_angle"
    with pytest.raises(ExerciseError, match=r"rules\[3\]\.feature"):
        parse(data)


def test_personal_tolerance_tightens_limit_to_typical():
    rule = parse(_squat_data()).rules[0]
    lean = lambda value, history: rule.violated(Context({"torso_lean": value}, Phase.DESCENDING, 0.0, history=history))
    assert not lean(55, {})
    assert lean(65, {})
    assert lean(45, {"torso_lean": [28, 30]})
    assert not lean(55, {"torso_lean": [50, 52]})


def test_save_and_delete(tmp_path, monkeypatch):
    monkeypatch.setattr(exercises, "EXERCISES_DIR", tmp_path)
    data = _squat_data()
    data["name"], data["label"] = "goblet", "Goblet squat"
    exercises.save(data)
    assert json.loads((tmp_path / "goblet.json").read_text())["label"] == "Goblet squat"
    with pytest.raises(ExerciseError, match="already exists"):
        exercises.save(data)

    data["name"] = "goblet-squat"
    exercises.save(data, replacing="goblet")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["goblet-squat.json"]
    assert exercises.get("goblet-squat").label == "Goblet squat"

    assert not exercises.delete("../squat")
    assert exercises.delete("goblet-squat")
    assert "goblet-squat" not in exercises.all_exercises()


def test_broken_files_are_reported_not_loaded(tmp_path, monkeypatch):
    monkeypatch.setattr(exercises, "EXERCISES_DIR", tmp_path)
    (tmp_path / "bad.json").write_text("{not json")
    (tmp_path / "wrongname.json").write_text(json.dumps(_squat_data()))
    assert exercises.all_exercises() == {}
    broken = exercises.broken_files()
    assert "not valid JSON" in broken["bad.json"][0]
    assert "squat.json" in broken["wrongname.json"][0]


def test_newer_formats_are_reported_as_such():
    data = _squat_data()
    data["format"] = 99
    with pytest.raises(ExerciseError, match="formats up to"):
        parse(data)


def test_files_use_the_lowest_format_that_holds_them():
    pushup = json.loads((SHIPPED / "pushup.json").read_text())
    assert parse(pushup).to_dict()["format"] == 1
    assert parse(_squat_data()).to_dict()["format"] == 2
