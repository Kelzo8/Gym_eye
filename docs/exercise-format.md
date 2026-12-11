# Exercise file format

Each exercise is a plain JSON file in `exercises/` (e.g. `exercises/squat.json`), so they can be copied between machines, committed or shared. The home page lists them and manages them without touching the files:
- **+ Add new** creates one from scratch in the editor, or imports a `.json` file exported elsewhere.
- **Manage** adds Edit, Duplicate, Export (download the file) and Delete to each exercise in place.

Files added or edited by hand are picked up without restarting the server; one that fails to load is shown, with the reason, while managing.

```json
{
  "format": 1,
  "name": "lunge",
  "label": "Lunge",
  "setup_hint": "Stand side-on, whole body in frame.",
  "view": "side",
  "reps": { "signal": "knee_angle", "top": 165, "start_above": 145, "min_range": 40,
            "depth": 100, "shallow_message": "Go lower: back knee towards the floor" },
  "required": ["hip", "knee", "ankle"],
  "calibrated": [],
  "rules": [
    { "id": "torso", "message": "Keep your torso upright", "severity": "warn", "during": "reps",
      "feature": "torso_lean", "above": 25, "joints": ["shoulder", "hip"] },
    { "id": "lockout", "message": "Stand all the way up", "severity": "tip", "during": "after_rep",
      "feature": "end", "below": 160 }
  ]
}
```

- **Counting reps:** `reps.signal` is the angle reps are counted on. A rep starts from above `start_above`, must bend by at least `min_range`, and counts once the angle is back at `top`.
- **Depth:** with `depth` set, a rep only counts if it gets deep enough; otherwise the app says `shallow_message`. `depth` is either:
  - an angle the signal must get below;
  - a condition on another measurement, met at the rep's deepest point and held for at least 0.1 s / two frames. For example, squats use `{"feature": "hip_depth", "above": -0.2}`: the hip within 0.2 torso lengths of knee height, i.e. near parallel. Knee angle alone isn't enough: lifting the heels tips the shins forward and closes the knee angle without the hips getting lower.
- **Rules:** each rule checks one `feature` against a limit, given as `above` or `below`.
  - `during` is one of:
    - `reps`: while moving;
    - `descent` or `ascent`;
    - `always`: also between reps;
    - `after_rep`: once per finished rep, using rep stats: `top`, `bottom`, `end`, `rom`, `descent_s`, `ascent_s`.
  - Frame features are listed in `gymeye/geometry.py` (`FEATURES`) and in the editor's dropdowns.
  - `warn` rules stop a rep counting as good and silence its number; `tip`s don't.
  - `hold` (seconds the fault must last) and `cooldown` (seconds before it repeats) are optional.
  - `personal_tolerance` also judges the feature against the person's own typical rep, so the limit becomes the median peak of their earlier reps plus the tolerance. That's useful where the normal value depends on build.
- **Starting position:** an optional `ready` condition (e.g. `{"feature": "torso_lean", "above": 50, "hint": "Get into the push-up position"}`) gates when reps may start.
- **Standing baseline:** features listed in `calibrated` are measured relative to their value while standing still at the top.
- **Format:** `format` is 1, or 2 for files whose `depth` is a condition. The app writes the lowest version a file needs, and an older server reading a newer file says it needs updating.
- **Validation:** every save is checked, and errors name the exact field (e.g. `rules[2].above: must be a number`).
