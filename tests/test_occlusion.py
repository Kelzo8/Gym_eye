"""Occlusion: clips with parts of the body out of frame or hidden behind an object, labelled by hand."""

import csv
import json
from pathlib import Path

import numpy as np
import pytest

from gymeye import exercises
from gymeye.analysis import Analyzer
from gymeye.geometry import body_yaw, classify_view, extract_features, in_frame_visibility
from gymeye.pose import IDX, Pose
from gymeye.session import read_recording, replay

from synthetic import pushup, rep_profile, squat

DATA = Path(__file__).parent / "data" / "occlusion"
LABELS = list(csv.DictReader((DATA / "labels.csv").open()))


GENERATED = json.loads((DATA / "generated" / "variants.json").read_text())["variants"]


def _check(exercise, frames, reps, faults, max_nag=0.1):
    results = replay(exercise, frames)
    fired = {e["id"] for r in results for e in r["events"]} - {"count"}
    assert results[-1]["reps"] == reps
    assert fired == set(faults)
    # Setup messages cover the screen, so they shouldn't appear during the set itself
    moving = [i for i, r in enumerate(results) if r["phase"] != "top"]
    in_set = results[moving[0]:moving[-1] + 1]
    assert np.mean([bool(r["setup"]["messages"]) for r in in_set]) <= max_nag
    return results


def _cues(field):
    return [f for f in field.split(";") if f]


@pytest.mark.parametrize("label", LABELS, ids=[f"{r['recording'][:8]} {r['occlusion']}" for r in LABELS])
def test_labelled_clip(label):
    """Known false cues are allowed here, and tracked by test_no_known_false_cues below."""
    _, frames = read_recording(DATA / label["recording"])
    _check(label["exercise"], frames, int(label["reps"]), _cues(label["faults"]) + _cues(label["known_false_cues"]))


KNOWN_FALSE = [r for r in LABELS if r["known_false_cues"]]


@pytest.mark.xfail(strict=True, reason="see known_false_cues in occulsion_recordsings/labels.csv")
@pytest.mark.parametrize("label", KNOWN_FALSE, ids=[r["recording"][:8] for r in KNOWN_FALSE])
def test_no_known_false_cues(label):
    _, frames = read_recording(DATA / label["recording"])
    results = replay(label["exercise"], frames)
    assert {e["id"] for r in results for e in r["events"]} - {"count"} == set(_cues(label["faults"]))


@pytest.mark.parametrize("variant", [
    pytest.param(v, marks=pytest.mark.xfail(reason=v["known_failure"], strict=True)) if "known_failure" in v else v
    for v in GENERATED
], ids=[v["name"] for v in GENERATED])
def test_generated_occlusion(variant):
    """A clean clip with an occluder drawn onto the pixels before pose estimation (tools/occlude.py)."""
    _, frames = read_recording(DATA / "generated" / f"{variant['name']}.jsonl.gz")
    _check(variant["exercise"], frames, variant["reps"], variant["faults"], variant.get("max_nag", 0.1))


@pytest.mark.parametrize("variant", [v for v in GENERATED if "known_failure" in v], ids=lambda v: v["name"])
def test_known_occlusion_failures_fail_safe(variant):
    """Where the model can't keep up, the app may miss reps but must not invent them."""
    _, frames = read_recording(DATA / "generated" / f"{variant['name']}.jsonl.gz")
    assert replay(variant["exercise"], frames)[-1]["reps"] <= variant["reps"]


def _crop_viewport(frames, left=0.0, right=1.0):
    """Moves the frame edges inwards, as if the camera had been placed closer, without re-running the model."""
    cropped = []
    for t, pose in frames:
        if pose is not None:
            image = pose.image.copy()
            image[:, 0] = (image[:, 0] - left) / (right - left)
            pose = Pose(image, pose.world, pose.visibility, (round(pose.size[0] * (right - left)), pose.size[1]))
        cropped.append((t, pose))
    return cropped


@pytest.mark.parametrize("right", [1.0, 0.9, 0.8, 0.7, 0.6])
def test_pushups_counted_as_the_frame_closes_in_on_the_feet(right):
    """The clean push-up set, with the frame edge moving from beyond the feet to just past the hips."""
    _, frames = read_recording(DATA / "IMG_6766.jsonl.gz")
    _check("pushup", _crop_viewport(frames, right=right), reps=3, faults=[])


def test_push_ups_need_the_hips_to_tell_a_plank():
    _, frames = read_recording(DATA / "IMG_6766.jsonl.gz")
    results = replay("pushup", _crop_viewport(frames, right=0.4))
    assert results[-1]["reps"] == 0
    assert any("hip" in m for r in results for m in r["setup"]["messages"])


def test_no_reps_once_the_arms_leave_the_frame():
    _, frames = read_recording(DATA / "IMG_6766.jsonl.gz")
    results = replay("pushup", _crop_viewport(frames, left=0.3))
    assert results[-1]["reps"] == 0
    assert any(m.startswith("Get your") for r in results for m in r["setup"]["messages"])


def test_out_of_frame_landmarks_are_not_visible():
    image = np.array([[0.5, 0.5], [1.02, 0.6], [0.3, -0.01]])
    assert in_frame_visibility(image, np.array([0.9, 0.8, 0.7])).tolist() == [0.9, 0.0, 0.0]


def _hide(pose, joints):
    for joint in joints:
        for side in ("left", "right"):
            pose.image[IDX[f"{side}_{joint}"]][0] = 1.2
    return pose


def test_hip_sag_still_measured_when_ankles_are_out_of_frame():
    pose = _hide(pushup(0, sag=80), ["ankle", "heel", "foot_index"])
    visibility = in_frame_visibility(pose.image, pose.visibility)
    features = extract_features(pose.pixels(), pose.world, visibility, "left")
    assert features["hip_sag"] > 0.15
    assert features["knee_angle"] is None


def test_pushups_counted_with_legs_out_of_frame():
    analyzer = Analyzer(exercises.get("pushup"))
    results = [analyzer.update(_hide(pushup(d), ["knee", "ankle", "heel", "foot_index"]), t) for t, d in rep_profile(3)]
    assert analyzer.counter.count == 3
    assert not results[-1]["setup"]["messages"]
    assert results[-1]["setup"]["limited"].startswith("Can't see your ankle, knee")


def test_squats_not_counted_without_the_knee():
    analyzer = Analyzer(exercises.get("squat"))
    results = [analyzer.update(_hide(squat(d), ["knee"]), t) for t, d in rep_profile(2)]
    assert analyzer.counter.count == 0
    assert results[-1]["setup"]["messages"] == ["Get your knee in frame"]


def test_side_on_when_shoulders_are_hidden_behind_an_object():
    pose = squat(0)
    px = pose.pixels()
    torso = np.linalg.norm(px[IDX["left_shoulder"]] - px[IDX["left_hip"]])
    # The model guesses hidden shoulders far apart, as if facing the camera; the hips stay side-on
    px[IDX["right_shoulder"]] = px[IDX["left_shoulder"]] - [0.4 * torso, 0]
    assert classify_view(body_yaw(px)) == "side"
