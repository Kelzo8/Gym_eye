"""Geometric features from 2D pixel landmarks and 3D world landmarks.

2D joint angles are only faithful when the limb lies roughly parallel to the image plane
(Foundations of CV, ch. 39/42), so exercises declare a preferred camera view and every angle
is also computed from the 3D world landmarks for comparison. Distances are divided by torso
length because image displacement scales with f/Z (ch. 47).
"""

from __future__ import annotations

import numpy as np

from .pose import IDX

IMAGE_UP = np.array([0.0, -1.0])

# Per-frame features from extract_features: (unit, description). Exercise files may refer to these by name.
FEATURES = {
    "knee_angle": ("°", "Knee bend: hip–knee–ankle, 180° = straight"),
    "hip_angle": ("°", "Hip bend: shoulder–hip–knee, 180° = straight"),
    "elbow_angle": ("°", "Elbow bend: shoulder–elbow–wrist, 180° = straight"),
    "body_line": ("°", "Straightness of shoulder–hip–ankle, 180° = straight"),
    "knee_angle_3d": ("°", "Knee bend from MediaPipe's 3D landmarks"),
    "hip_angle_3d": ("°", "Hip bend from MediaPipe's 3D landmarks"),
    "elbow_angle_3d": ("°", "Elbow bend from MediaPipe's 3D landmarks"),
    "body_line_3d": ("°", "Shoulder–hip–ankle straightness from MediaPipe's 3D landmarks"),
    "torso_lean": ("°", "Torso angle from vertical: 0° upright, 90° horizontal"),
    "hip_sag": ("torso lengths", "Hip below (+) or above (−) the shoulder–ankle line"),
    "head_drop": ("torso lengths", "Ear below (+) or above (−) the line of the torso"),
    "hip_depth": ("torso lengths", "Hip below (+) or above (−) knee height"),
    "foot_pitch": ("°", "Foot tilt, heel up (+); usually calibrated to standing"),
    "knee_past_toe": ("torso lengths", "How far the knee travels past the toes"),
}
# Shoulder and hip width / torso length in the image when facing the camera, measured on a real person
FRONTAL_SHOULDER_RATIO = 0.65
FRONTAL_HIP_RATIO = 0.40
JOINTS = ("ear", "shoulder", "elbow", "wrist", "hip", "knee", "ankle", "heel", "toe")
# The joints each feature is measured from; body_line and hip_sag extrapolate a hidden ankle from hip and knee
FEATURE_JOINTS = {
    "knee_angle": ("hip", "knee", "ankle"),
    "hip_angle": ("shoulder", "hip", "knee"),
    "elbow_angle": ("shoulder", "elbow", "wrist"),
    "body_line": ("shoulder", "hip", "ankle"),
    "torso_lean": ("shoulder", "hip"),
    "hip_sag": ("shoulder", "hip", "ankle"),
    "head_drop": ("ear", "shoulder", "hip"),
    "hip_depth": ("hip", "knee"),
    "foot_pitch": ("heel", "toe"),
    "knee_past_toe": ("knee", "heel", "toe"),
}
FEATURE_JOINTS.update({f"{name}_3d": FEATURE_JOINTS[name] for name in
                       ("knee_angle", "hip_angle", "elbow_angle", "body_line")})


def side_indices(side: str) -> dict[str, int]:
    names = {joint: f"{side}_{joint}" for joint in JOINTS}
    names["toe"] = f"{side}_foot_index"
    return {joint: IDX[name] for joint, name in names.items()}


def _unit(v: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(v)
    return v / n if n > 1e-9 else v


def angle_between(u: np.ndarray, v: np.ndarray) -> float:
    return float(np.degrees(np.arccos(np.clip(np.dot(_unit(u), _unit(v)), -1.0, 1.0))))


def joint_angle(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> float:
    """Interior angle at b in degrees, for 2D or 3D points."""
    return angle_between(a - b, c - b)


def signed_offset(p: np.ndarray, a: np.ndarray, b: np.ndarray) -> float:
    """Perpendicular distance of p from line ab, positive when p is below the line in the image."""
    d = _unit(b - a)
    n = np.array([-d[1], d[0]])
    if n[1] < 0:
        n = -n
    return float(np.dot(p - a, n))


def pick_side(visibility: np.ndarray, current: str | None = None, margin: float = 0.15) -> str:
    """The side nearer the camera is more visible; the margin stops it flip-flopping."""
    score = {s: float(np.mean([visibility[i] for i in side_indices(s).values()])) for s in ("left", "right")}
    best = max(score, key=score.get)
    if current is not None and score[current] + margin >= score[best]:
        return current
    return best


def body_yaw(px: np.ndarray) -> float:
    """Torso rotation from foreshortening: 0° faces the camera, 90° is side-on.

    Under a near-orthographic camera, shoulder and hip widths shrink with |cos(yaw)| while torso
    length doesn't, so each width ratio gives a yaw. It uses only torso landmarks, so turning the
    head to look at the camera doesn't change it. Shoulders and hips are judged separately and the
    more side-on reading wins: a girdle hidden behind an object is guessed too wide, never too narrow.
    """
    shoulders = np.linalg.norm(px[IDX["left_shoulder"]] - px[IDX["right_shoulder"]])
    hips = np.linalg.norm(px[IDX["left_hip"]] - px[IDX["right_hip"]])
    torso = max(np.linalg.norm(
        (px[IDX["left_shoulder"]] + px[IDX["right_shoulder"]]) / 2 - (px[IDX["left_hip"]] + px[IDX["right_hip"]]) / 2
    ), 1e-6)
    yaw = lambda width, frontal: np.degrees(np.arccos(np.clip(width / torso / frontal, 0.0, 1.0)))
    return float(max(yaw(shoulders, FRONTAL_SHOULDER_RATIO), yaw(hips, FRONTAL_HIP_RATIO)))


def in_frame_visibility(image: np.ndarray, visibility: np.ndarray) -> np.ndarray:
    """Visibility with landmarks outside the image set to 0: those are guesses, however confident the model is."""
    inside = np.all((image >= 0.0) & (image <= 1.0), axis=1)
    return np.where(inside, visibility, 0.0)


def body_yaw_3d(world: np.ndarray) -> float:
    """Yaw from MediaPipe's learned depth. Shown for comparison only: it drifts towards frontal when the face is visible."""
    across = (world[IDX["right_shoulder"]] - world[IDX["left_shoulder"]]) + (
        world[IDX["right_hip"]] - world[IDX["left_hip"]]
    )
    return float(np.degrees(np.arctan2(abs(across[2]), abs(across[0]))))


# Enter/exit thresholds (degrees of yaw). The gap is hysteresis, so a reading hovering near a
# threshold doesn't flip the view back and forth.
SIDE_ENTER, SIDE_EXIT = 50, 40
FRONT_ENTER, FRONT_EXIT = 25, 35


def classify_view(yaw: float, previous: str | None = None) -> str:
    if yaw >= SIDE_ENTER or (previous == "side" and yaw > SIDE_EXIT):
        return "side"
    if yaw <= FRONT_ENTER or (previous == "front" and yaw < FRONT_EXIT):
        return "front"
    return "oblique"


def foot_pitch(heel: np.ndarray, toe: np.ndarray, up: np.ndarray = IMAGE_UP) -> float:
    """Tilt of the heel→toe line in degrees, positive when the heel is higher than the toe.

    An angle is normalised by foot length, which separates a real heel raise from landmark
    jitter far better than heel height divided by torso length.
    """
    d = toe - heel
    rise = -np.dot(d, up)
    run = abs(np.dot(d, np.array([-up[1], up[0]])))
    return float(np.degrees(np.arctan2(rise, run)))


def framing(image: np.ndarray, visibility: np.ndarray, indices, min_visibility: float = 0.5,
            margin: float = 0.02) -> tuple[list[int], float]:
    """Required landmarks that are hidden or off-frame, and how much of the frame the body spans."""
    missing = [
        i for i in indices
        if visibility[i] < min_visibility or not (margin <= image[i, 0] <= 1 - margin and margin <= image[i, 1] <= 1 - margin)
    ]
    seen = image[visibility >= min_visibility]
    extent = float(np.max(seen.max(axis=0) - seen.min(axis=0))) if len(seen) >= 2 else 0.0
    return missing, extent


def extract_features(px: np.ndarray, world: np.ndarray, visibility: np.ndarray, side: str,
                     min_visibility: float = 0.5) -> dict[str, float | None]:
    """Per-frame features for one body side. A feature is None if any landmark it needs is not visible."""
    j = side_indices(side)
    up = IMAGE_UP
    P = {k: px[i] for k, i in j.items()}
    W = {k: world[i] for k, i in j.items()}
    f: dict[str, float | None] = {}

    seen = lambda name: visibility[j[name]] >= min_visibility

    def put(name: str, needs: tuple[str, ...], fn) -> None:
        f[name] = float(fn()) if all(seen(n) for n in needs) else None

    # A hidden ankle is extrapolated along the thigh: with a straight leg and the shin about as long as
    # the thigh, it sits one thigh-length beyond the knee
    leg_needs = ("ankle",) if seen("ankle") else ("hip", "knee")
    if not seen("ankle"):
        P["leg_end"], W["leg_end"] = 2 * P["knee"] - P["hip"], 2 * W["knee"] - W["hip"]
    else:
        P["leg_end"], W["leg_end"] = P["ankle"], W["ankle"]
    for name, (a, b, c), needs in (
        ("knee_angle", ("hip", "knee", "ankle"), ("hip", "knee", "ankle")),
        ("hip_angle", ("shoulder", "hip", "knee"), ("shoulder", "hip", "knee")),
        ("elbow_angle", ("shoulder", "elbow", "wrist"), ("shoulder", "elbow", "wrist")),
        ("body_line", ("shoulder", "hip", "leg_end"), ("shoulder", "hip", *leg_needs)),
    ):
        put(name, needs, lambda: joint_angle(P[a], P[b], P[c]))
        put(f"{name}_3d", needs, lambda: joint_angle(W[a], W[b], W[c]))

    put("scale", ("shoulder", "hip"), lambda: np.linalg.norm(P["shoulder"] - P["hip"]))
    put("torso_lean", ("shoulder", "hip"), lambda: angle_between(P["shoulder"] - P["hip"], up))

    s = f["scale"]
    if not s:
        return f
    forward = np.array([-up[1], up[0]])
    if visibility[j["heel"]] >= min_visibility and visibility[j["toe"]] >= min_visibility:
        forward *= np.sign(np.dot(P["toe"] - P["heel"], forward)) or 1.0

    put("hip_sag", ("shoulder", "hip", *leg_needs), lambda: signed_offset(P["hip"], P["shoulder"], P["leg_end"]) / s)
    put("head_drop", ("ear", "shoulder", "hip"), lambda: signed_offset(P["ear"], P["hip"], P["shoulder"]) / s)
    put("hip_depth", ("hip", "knee"), lambda: np.dot(P["knee"] - P["hip"], up) / s)
    put("foot_pitch", ("heel", "toe"), lambda: foot_pitch(P["heel"], P["toe"], up))
    put("knee_past_toe", ("knee", "heel", "toe"), lambda: np.dot(P["knee"] - P["toe"], forward) / s)
    return f
