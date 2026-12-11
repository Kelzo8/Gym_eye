import math
from pathlib import Path

import numpy as np
import pytest

from gymeye import exercises
from gymeye.analysis import Analyzer
from gymeye.filters import Derivative, OneEuroFilter
from gymeye.geometry import body_yaw, classify_view, joint_angle, signed_offset
from gymeye.pose import IDX
from gymeye.reps import RepCounter
from gymeye.session import read_recording, replay

from synthetic import pushup, rep_profile, squat

DATA = Path(__file__).parent / "data"


def test_joint_angle():
    assert joint_angle(np.array([1, 0]), np.zeros(2), np.array([0, 1])) == pytest.approx(90)
    assert joint_angle(np.array([-1, 0, 0]), np.zeros(3), np.array([1, 0, 0])) == pytest.approx(180)


def test_signed_offset_positive_below_line():
    a, b = np.array([0.0, 0.0]), np.array([10.0, 0.0])
    assert signed_offset(np.array([5.0, 2.0]), a, b) == pytest.approx(2)
    assert signed_offset(np.array([5.0, -2.0]), b, a) == pytest.approx(-2)


def test_side_view_yaw():
    assert classify_view(body_yaw(squat(0).pixels())) == "side"


def test_side_on_while_looking_at_camera():
    pose = squat(0)
    # Face turned to the camera: both eyes and ears spread out, and the learned depth reads as frontal
    for name, dx in (("left_ear", -40), ("right_ear", 40), ("left_eye", -15), ("right_eye", 15)):
        pose.image[IDX[name]] = pose.image[IDX["left_shoulder"]] + np.array([dx, -90]) / np.array(pose.size)
    for side, sign in (("left", 1), ("right", -1)):
        pose.world[IDX[f"{side}_shoulder"], [0, 2]] = [0.18 * sign, 0.0]
        pose.world[IDX[f"{side}_hip"], [0, 2]] = [0.1 * sign, 0.0]
    assert classify_view(body_yaw(pose.pixels())) == "side"


def test_facing_camera_yaw():
    pose = squat(0)
    px = pose.pixels()
    torso = np.linalg.norm(px[IDX["left_shoulder"]] - px[IDX["left_hip"]])
    # Real frontal proportions: shoulders ≈ 0.65 and hips ≈ 0.4 torso lengths wide
    for joint, half_width in (("shoulder", 0.325 * torso), ("hip", 0.2 * torso)):
        centre = px[IDX[f"left_{joint}"]].copy()
        px[IDX[f"left_{joint}"]] = centre + [half_width, 0]
        px[IDX[f"right_{joint}"]] = centre - [half_width, 0]
    assert classify_view(body_yaw(px)) == "front"


def test_one_euro_reduces_jitter():
    rng = np.random.default_rng(0)
    f = OneEuroFilter(min_cutoff=1.0, beta=0.0)
    noisy = 100 + rng.normal(0, 2, 300)
    out = [f(x, k / 30) for k, x in enumerate(noisy)]
    assert np.std(out[30:]) < 0.5 * np.std(noisy)


def test_derivative_of_ramp():
    d = Derivative(cutoff=5.0)
    for k in range(60):
        v = d(10.0 * k / 30, k / 30)
    assert v == pytest.approx(10.0, rel=0.05)


def _run_counter(signal, fps=30.0):
    counter, d = RepCounter(up_threshold=165, start_min=145, min_rom=30), Derivative()
    events = []
    for k, value in enumerate(signal):
        events += counter.update(k / fps, value, d(value, k / fps))
    return counter, events


def test_counts_noisy_reps():
    rng = np.random.default_rng(1)
    t = np.arange(0, 15, 1 / 30)
    angle = 170 - 50 * (1 - np.cos(2 * np.pi * np.clip(t - 1, 0, 12) / 2.4)) + rng.normal(0, 1.0, len(t))
    counter, _ = _run_counter(angle)
    assert counter.count == 5


def test_ignores_small_twitches():
    t = np.arange(0, 10, 1 / 30)
    counter, events = _run_counter(170 - 10 * (1 - np.cos(2 * np.pi * t / 2)))
    assert counter.count == 0


def test_counts_rep_without_lockout():
    t = np.arange(0, 3, 1 / 30)
    full = 170 - 50 * (1 - np.cos(2 * np.pi * t / 3))
    # Comes back up only to 150°, below up_threshold, then holds there
    partial = np.where(t < 1.5, 170 - 50 * (1 - np.cos(2 * np.pi * t / 3)), 70 + 40 * (1 - np.cos(2 * np.pi * (t - 1.5) / 3)))
    angle = np.concatenate([np.full(30, 170.0), full, partial, np.full(45, 150.0)])
    counter, _ = _run_counter(angle)
    assert counter.count == 2


def test_discovers_default_exercises():
    assert {"squat", "pushup"} <= set(exercises.all_exercises())


def _drive(name, pose_fn, **kw):
    analyzer = Analyzer(exercises.get(name))
    fired, results = set(), []
    for t, d in rep_profile(**kw):
        r = analyzer.update(pose_fn(d), t)
        results.append(r)
        fired |= {e["id"] for e in r["events"]}
    return analyzer, fired, results


def test_good_squats():
    analyzer, fired, results = _drive("squat", squat, n_reps=3)
    assert results[-1]["setup"]["ok"], results[-1]["setup"]
    assert analyzer.counter.count == 3
    assert analyzer.good_reps == 3, fired
    assert "shallow" not in fired


def test_shallow_squats_are_not_counted():
    analyzer, fired, results = _drive("squat", squat, n_reps=3, depth=0.45)
    assert analyzer.counter.count == 0
    assert sum(e["id"] == "shallow" for r in results for e in r["events"]) == 3


def test_only_deep_reps_count():
    analyzer = Analyzer(exercises.get("squat"))
    shallow_events = 0
    for t, d in rep_profile(n_reps=4):
        # Second and fourth reps only go half way down
        half = int((t - 1.5) / 2.5) in (1, 3)
        r = analyzer.update(squat(d * (0.45 if half else 1.0)), t)
        shallow_events += sum(e["id"] == "shallow" for e in r["events"])
    assert (analyzer.counter.count, shallow_events) == (2, 2)


def test_shallow_pushups_are_not_counted():
    analyzer, fired, _ = _drive("pushup", pushup, n_reps=2, depth=0.55)
    assert analyzer.counter.count == 0
    assert "shallow" in fired


def test_squat_forward_lean():
    _, fired, _ = _drive("squat", lambda d: squat(d, lean=10 + 60 * d), n_reps=2)
    assert "torso_lean" in fired


def test_squat_heels_lifting():
    _, fired, _ = _drive("squat", lambda d: squat(d, heel_lift=60 * d), n_reps=2)
    assert "heels" in fired


def test_good_pushups():
    analyzer, fired, results = _drive("pushup", pushup, n_reps=3)
    assert results[-1]["setup"]["ok"], results[-1]["setup"]
    assert analyzer.counter.count == 3
    assert analyzer.good_reps == 3, fired


def test_pushup_sagging_hips():
    analyzer, fired, _ = _drive("pushup", lambda d: pushup(d, sag=80), n_reps=2)
    assert analyzer.counter.count == 2
    assert "hips_sag" in fired
    assert analyzer.good_reps == 0


def test_summary_lists_issues_per_rep():
    analyzer, _, _ = _drive("squat", lambda d: squat(d, heel_lift=60 * d), n_reps=3)
    summary = analyzer.summary()
    heels = next(i for i in summary["issues"] if i["id"] == "heels")
    assert (summary["reps"], summary["good_reps"], heels["reps"]) == (3, 0, 3)
    assert summary["issues"][0]["severity"] == "warn"
    assert len(summary["rep_log"]) == 3


def test_summary_reports_reps_not_counted():
    analyzer, _, _ = _drive("squat", squat, n_reps=3, depth=0.45)
    summary = analyzer.summary()
    assert (summary["reps"], summary["not_counted"]) == (0, 3)
    assert summary["issues"][0]["id"] == "shallow"


def test_summary_flushes_unsettled_rep():
    analyzer = Analyzer(exercises.get("squat"))
    # End the session right after the last rep is counted, before its lockout settles
    for t, d in rep_profile(n_reps=2, rest=1.5):
        if t > 1.5 + 2 * 2.5 - 0.3 and analyzer.counter.pending is not None:
            break
        analyzer.update(squat(d), t)
    assert len(analyzer.summary()["rep_log"]) == analyzer.counter.count


def test_real_recording_side_on_while_looking_at_camera():
    """Four real squats filmed side-on; for the first two the person looks at the camera.

    The second stops with the hip 0.22 torso lengths above knee height, short of near-parallel.
    """
    meta, frames = read_recording(DATA / "squat_side_on_looking_at_camera.jsonl")
    results = replay(meta["exercise"], frames)
    assert results[-1]["reps"] == 3
    assert not any("Turn side-on to the camera" in r["setup"]["messages"] for r in results if r["phase"] != "top")
    warnings = [e["id"] for r in results for e in r["events"] if e["severity"] == "warn"]
    assert warnings == ["shallow"]


def test_rep_number_only_spoken_without_warnings():
    _, _, clean = _drive("squat", squat, n_reps=2)
    _, _, leaning = _drive("squat", lambda d: squat(d, lean=10 + 60 * d), n_reps=2)
    counts = lambda results: [e for r in results for e in r["events"] if e["id"] == "count"]
    assert [e.get("say") for e in counts(clean)] == ["1", "2"]
    assert [e["message"] for e in counts(leaning)] == ["Rep 1", "Rep 2"]
    assert not any("say" in e for e in counts(leaning))


def test_real_recording_forward_lean():
    """Three real squats: the first upright (peak lean 26°), the second leaning forward (40°)."""
    meta, frames = read_recording(DATA / "squat_forward_lean_rep2.jsonl")
    results = replay(meta["exercise"], frames)
    lean_during = {r["reps"] + 1 for r in results for e in r["events"] if e["id"] == "torso_lean"}
    assert 1 not in lean_during
    assert 2 in lean_during


def test_real_recording_heels_lift():
    """A real squat with the heels lifting; the tracked side switches during setup."""
    meta, frames = read_recording(DATA / "squat_heels_lift.jsonl")
    results = replay(meta["exercise"], frames)
    assert results[-1]["reps"] == 1
    assert any(e["id"] == "heels" for r in results for e in r["events"])


def test_real_recordings_flat_heels_not_flagged():
    for name in ("squat_side_on_looking_at_camera.jsonl", "squat_forward_lean_rep2.jsonl"):
        meta, frames = read_recording(DATA / name)
        results = replay(meta["exercise"], frames)
        reps_flagged = {r["reps"] + 1 for r in results for e in r["events"] if e["id"] == "heels"}
        # Rep 3 of the forward-lean clip is unlabelled for heels
        assert not reps_flagged - {3}, (name, reps_flagged)


def test_real_recording_long_femur_good_squats_not_flagged():
    """A second person, thighs 0.82 torso lengths long, leans ~50° in squats that stop above parallel."""
    meta, frames = read_recording(DATA / "squat_long_femur_good.jsonl")
    results = replay(meta["exercise"], frames)
    cues = [e["id"] for r in results for e in r["events"] if e["id"] != "count"]
    assert cues == ["shallow"] * 3


def _lean_by_rep(leans):
    """Runs one synthetic squat per peak lean and returns the reps where "chest up" fired."""
    analyzer, flagged, period, rest = Analyzer(exercises.get("squat")), set(), 2.5, 1.5
    for t, d in rep_profile(n_reps=len(leans), period=period, rest=rest):
        rep = min(max(int((t - rest) / period), 0), len(leans) - 1)
        r = analyzer.update(squat(d, lean=8 + (leans[rep] - 8) * d), t)
        flagged |= {rep + 1 for e in r["events"] if e["id"] == "torso_lean"}
    return flagged


def test_lean_judged_against_persons_typical_rep():
    assert _lean_by_rep([28, 28, 45, 28]) == {3}
    assert _lean_by_rep([50, 52, 50, 51]) == set()
    assert _lean_by_rep([65, 28]) == {1}


def test_real_recording_pushup_knees_down():
    """Two push-ups from the knees: flagged, and the rep numbers aren't spoken."""
    meta, frames = read_recording(DATA / "pushup_knees_down.jsonl")
    results = replay(meta["exercise"], frames)
    events = [e for r in results for e in r["events"]]
    assert results[-1]["reps"] == 2
    assert any(e["id"] == "knees" for e in events)
    assert not any("say" in e for e in events if e["id"] == "count")


def test_real_recording_fast_pushups_counted_on_time():
    """Eleven fast push-ups at ~10 fps, one with its top hidden by a 350 ms frame gap."""
    meta, frames = read_recording(DATA / "pushup_fast_low_fps.jsonl")
    results = replay(meta["exercise"], frames)
    counted = [r["t"] for r in results for e in r["events"] if e["id"] == "count"]
    assert len(counted) == 11
    # Whenever the raw elbow angle gets back to the top threshold after a bottom, that rep has
    # already been counted (by that frame), rather than when the next rep starts
    top_angle = exercises.get("pushup").up_threshold
    bottom_t = None
    for r in results:
        raw = (r.get("signal") or {}).get("raw")
        if raw is not None and raw < 90:
            bottom_t = r["t"]
        elif bottom_t is not None and raw is not None and raw >= top_angle:
            assert any(bottom_t < c <= r["t"] for c in counted), (bottom_t, r["t"])
            bottom_t = None


def test_getting_out_of_position_is_not_warned():
    """After the last push-up the person drops to their knees to get up; that isn't a rep, so no warnings."""
    meta, frames = read_recording(DATA / "pushup_fast_low_fps.jsonl")
    results = replay(meta["exercise"], frames)
    assert not [e["id"] for r in results for e in r["events"] if e["id"] != "count"]
