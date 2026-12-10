from ..reps import ALL_PHASES
from .base import Exercise, Rule

MAX_HIP_SAG = 0.15  # hip offset from the shoulder–ankle line, in torso lengths
MAX_HIP_PIKE = 0.20
MAX_HEAD_DROP = 0.30
LOCKOUT_ELBOW_ANGLE = 150
MIN_KNEE_ANGLE = 140  # straight legs read 155–165°; knees on the floor read 114–120°
MIN_PLANK_LEAN = 50  # torso angle from vertical that counts as lying down


class PushUp(Exercise):
    name = "pushup"
    label = "Push-up"
    description = "Standard push-up from the toes."
    setup_hint = "Put the phone on the floor 2 m to your side, so it sees you side-on from head to feet."
    preferred_view = "side"

    signal = "elbow_angle"
    up_threshold = 155
    start_min = 140
    min_rom = 35
    depth = 95
    shallow_message = "Go lower: chest towards the floor, elbows to 90°. That one didn't count"

    required = ("shoulder", "elbow", "wrist", "hip", "knee", "ankle")
    ready_hint = "Get into the push-up position"

    rules = (
        Rule("hips_sag", "Hips are sagging: brace your core and squeeze your glutes",
             lambda c: c["hip_sag"] > MAX_HIP_SAG, phases=ALL_PHASES, joints=("hip",), hold=0.4),
        Rule("hips_pike", "Hips too high: lower them into a straight line",
             lambda c: c["hip_sag"] < -MAX_HIP_PIKE, phases=ALL_PHASES, joints=("hip",), hold=0.4),
        Rule("knees", "Knees off the floor: keep your legs straight",
             lambda c: c["knee_angle"] < MIN_KNEE_ANGLE, phases=ALL_PHASES, joints=("knee",), hold=0.4),
        Rule("lockout", "Straighten your arms fully at the top",
             lambda c: c.rep.end < LOCKOUT_ELBOW_ANGLE, when="rep", severity="tip", joints=("elbow",)),
        Rule("head", "Keep your head in line with your body",
             lambda c: c["head_drop"] > MAX_HEAD_DROP, severity="tip", phases=ALL_PHASES, joints=("ear",)),
    )

    @classmethod
    def ready(cls, features):
        return (features.get("torso_lean") or 0) > MIN_PLANK_LEAN
