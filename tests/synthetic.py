"""Side-on stick figures for driving the pipeline without a camera."""

import math

import numpy as np

from gymeye.pose import IDX, Pose

PORTRAIT = (720, 1280)
LANDSCAPE = (1280, 720)
SHIN, THIGH, TORSO = 220.0, 230.0, 280.0


def _rotate(v, deg):
    r = math.radians(deg)
    return np.array([v[0] * math.cos(r) - v[1] * math.sin(r), v[0] * math.sin(r) + v[1] * math.cos(r)])


def _pose_from_left(points: dict[str, np.ndarray], size: tuple[int, int]) -> Pose:
    """Builds a Pose facing +x with the left side towards the camera and the right side mostly hidden."""
    image = np.zeros((33, 2))
    world = np.zeros((33, 3))
    visibility = np.full(33, 0.2)
    hip = points["hip"]
    for joint, p in points.items():
        name = "foot_index" if joint == "toe" else joint
        for side, z, vis in (("left", 0.12, 0.95), ("right", -0.12, 0.3)):
            i = IDX[f"{side}_{name}"]
            image[i] = (p + np.array([3.0 if side == "right" else 0.0, 0.0])) / np.array(size)
            world[i] = [(p[0] - hip[0]) / 400, (p[1] - hip[1]) / 400, z]
            visibility[i] = vis
    return Pose(image, world, visibility, size)


def squat(depth: float, lean: float | None = None, heel_lift: float = 0.0) -> Pose:
    """depth 0 = standing, 1 = deep squat (~65° knee). `lean` overrides the torso angle from vertical.
    `heel_lift` raises the heel by that many pixels; the foot is ~95 px long."""
    ankle = np.array([360.0, 1100.0])
    heel = ankle + np.array([-25.0, 20.0 - heel_lift])
    toe = ankle + np.array([70.0, 20.0])
    shin_tilt = 35 * depth
    knee = ankle + SHIN * np.array([math.sin(math.radians(shin_tilt)), -math.cos(math.radians(shin_tilt))])
    knee_angle = 178 - 113 * depth
    to_ankle = (ankle - knee) / SHIN
    candidates = [knee + THIGH * _rotate(to_ankle, s * knee_angle) for s in (1, -1)]
    hip = min(candidates, key=lambda p: p[0])
    lean = 8 + 20 * depth if lean is None else lean
    shoulder = hip + TORSO * np.array([math.sin(math.radians(lean)), -math.cos(math.radians(lean))])
    ear = shoulder + 70 * np.array([math.sin(math.radians(lean)), -math.cos(math.radians(lean))])
    elbow = shoulder + np.array([60.0, 120.0])
    wrist = elbow + np.array([90.0, -20.0])
    return _pose_from_left(dict(ear=ear, shoulder=shoulder, elbow=elbow, wrist=wrist, hip=hip, knee=knee,
                                ankle=ankle, heel=heel, toe=toe), PORTRAIT)


def pushup(depth: float, sag: float = 0.0) -> Pose:
    """depth 0 = arms locked out, 1 = chest near the floor (~70° elbow). `sag` drops the hips, in pixels."""
    floor = 620.0
    ankle = np.array([1100.0, floor - 20])
    wrist = np.array([250.0, floor])
    upper_arm, forearm = 170.0, 160.0
    elbow_angle = 175 - 105 * depth
    # Shoulder sits above the wrist; the elbow bends backwards towards the feet
    forearm_dir = np.array([math.sin(math.radians(10 * depth)), -math.cos(math.radians(10 * depth))])
    elbow = wrist + forearm * forearm_dir
    candidates = [elbow + upper_arm * _rotate(-forearm_dir, s * elbow_angle) for s in (1, -1)]
    shoulder = min(candidates, key=lambda p: p[0])
    hip = shoulder + 0.5 * (ankle - shoulder) + np.array([0.0, sag])
    knee = hip + 0.5 * (ankle - hip)
    ear = shoulder + np.array([-60.0, -15.0])
    heel = ankle + np.array([0.0, -20.0])
    toe = ankle + np.array([10.0, 20.0])
    return _pose_from_left(dict(ear=ear, shoulder=shoulder, elbow=elbow, wrist=wrist, hip=hip, knee=knee,
                                ankle=ankle, heel=heel, toe=toe), LANDSCAPE)


def rep_profile(n_reps: int, period: float = 2.5, fps: float = 30.0, rest: float = 1.5, depth: float = 1.0):
    """(t, depth) samples: rest, then n smooth reps, then rest."""
    total = rest + n_reps * period + rest
    for k in range(int(total * fps)):
        t = k / fps
        phase = (t - rest) / period
        d = depth * 0.5 * (1 - math.cos(2 * math.pi * phase)) if 0 <= phase < n_reps else 0.0
        yield t, d
