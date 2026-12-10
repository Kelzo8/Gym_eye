from ..reps import Phase
from .base import Exercise, Rule

# How far forward a good squat leans depends on build: someone with thighs 0.82 torso lengths long
# leaned 48–52° in good reps, someone at 0.73 leaned 17–30° and 40° was a visible fault for them.
# So lean is judged against the person's own typical rep, with an absolute cap.
LEAN_TOLERANCE = 12  # degrees beyond the person's typical peak lean
MAX_TORSO_LEAN = 60  # degrees from vertical, applies from the first rep
MAX_HEEL_PITCH = 10  # degrees of foot tilt above standing; flat heels peaked at 9.5° briefly, a heel raise at 15.6°
MAX_KNEE_PAST_TOE = 0.35
MIN_DESCENT_S = 0.5
LOCKOUT_KNEE_ANGLE = 160


def lean_limit(c) -> float:
    typical = c.typical("torso_lean")
    return MAX_TORSO_LEAN if typical is None else min(MAX_TORSO_LEAN, typical + LEAN_TOLERANCE)


class Squat(Exercise):
    name = "squat"
    label = "Squat"
    description = "Bodyweight or barbell back squat."
    setup_hint = "Stand side-on to the camera, 2–3 m away, with your whole body from head to feet in frame."
    preferred_view = "side"

    signal = "knee_angle"
    up_threshold = 165
    start_min = 145
    min_rom = 30
    depth = 100  # knee angle at roughly thighs parallel, once the shin tilts forward
    shallow_message = "Go lower: get your hips down to knee height. That one didn't count"

    required = ("shoulder", "hip", "knee", "ankle", "heel", "toe")
    calibrated = ("foot_pitch",)
    personal = ("torso_lean",)

    rules = (
        Rule("torso_lean", "Chest up: you're leaning too far forward",
             lambda c: c["torso_lean"] > lean_limit(c), joints=("shoulder", "hip")),
        Rule("heels", "Keep your heels on the floor",
             lambda c: c["foot_pitch"] > MAX_HEEL_PITCH, joints=("heel",)),
        Rule("knees_forward", "Push your hips back more: knees are travelling far past your toes",
             lambda c: c["knee_past_toe"] > MAX_KNEE_PAST_TOE, severity="tip", phases=(Phase.DESCENDING,),
             joints=("knee", "toe")),
        Rule("tempo", "Slow down and control the way down",
             lambda c: c.rep.descent_s < MIN_DESCENT_S, when="rep", severity="tip"),
        Rule("lockout", "Stand all the way up at the top",
             lambda c: c.rep.end < LOCKOUT_KNEE_ANGLE, when="rep", severity="tip", joints=("knee", "hip")),
    )
