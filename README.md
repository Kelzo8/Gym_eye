# GymEye

Prop an iPhone on a stand, and GymEye watches your squats and push-ups. It counts reps and gives live form feedback.

The phone streams camera frames over the tailnet to a Python server. The server runs MediaPipe Pose and a hand-built analysis pipeline, then sends back landmarks, rep counts and cues. The phone draws the skeleton, shows warnings and (optionally) speaks them.

```
iPhone (Safari / home-screen app) ──JPEG + capture timestamp over WSS──▶ aiohttp server (Mac)
        ◀── JSON: landmarks, phase, reps, feedback events, timings ──
                         │
   decode → MediaPipe PoseLandmarker (VIDEO mode) → One-Euro smoothing → side selection
   → 2D/3D geometric features → setup checks (framing, view) → standing-baseline calibration
   → rep state machine (angle + angular velocity) → form rules → optional recording
```

## Running

```sh
uv run server.py                 # http://127.0.0.1:8080 (model downloads on first run)
tailscale serve --bg 8080        # HTTPS on the tailnet; the camera requires a secure context
```

Open `https://<machine>.<tailnet>.ts.net/` on the phone; the server prints the exact URL. To install it as an app, use Share → Add to Home Screen.

Options: `--model lite|full|heavy` trades speed against accuracy, and `--port`.

On the phone:
- **Debug** shows throughput, round-trip and per-stage latency, the raw/filtered/3D angle, velocity, view yaw (2D foreshortening vs MediaPipe 3D), plus a live sparkline.
- **Record** saves raw landmarks to `recordings/`.
- **Voice** speaks cues. The server renders them with macOS `say` and caches them in `cache/speech/`, and the phone plays them as ordinary audio, so they're audible with the iPhone on silent. Other platforms fall back to the browser's speech synthesis.
- **Stop** shows a session summary: total and good reps, how many attempts weren't deep enough to count, each form issue with how many reps it affected, and a colour-coded strip with one square per rep.

## Viewing recordings

**Recordings** on the home page opens `/recordings`, which lists every saved set. Opening one gives you:
- a skeleton player: play, pause, scrub, ¼× to 2× speed;
- a chart of the rep-counting angle over time (smoothed 2D, raw 2D, MediaPipe 3D), with rep completions, warnings and tips marked. Hover for values; tap or drag to seek;
- the cue list and a per-rep table (lowest angle, time down and up, issues). Tap a row to jump there.

Recordings are replayed through the *current* analysis code, so after changing a threshold the viewer shows how the new rules judge old sets. Results are cached per file, using its modification time.

## Offline analysis

```sh
uv run tools/analyze.py run clip.mp4 --exercise squat --plot   # any phone video → recording + plot
uv run tools/analyze.py plot recordings/<file>.jsonl --beta 1   # replay with different filter params
uv run tools/analyze.py sweep recordings/<file>.jsonl           # jitter vs lag table
uv run tools/analyze.py eval labels.csv                         # rep-count accuracy, fault precision/recall
```

Recordings hold the *unfiltered* landmarks, so filtering, thresholds and rules can be re-tuned and replayed without re-running the model.

`labels.csv` columns: `video,exercise,reps,faults` (faults are `;`-separated rule ids, e.g. `shallow;heels`).

## Exercises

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
- **Validation:** every save is checked, and errors name the exact field (e.g. `rules[2].above: must be a number`).

## Computer vision notes

These are the parts of *Foundations of Computer Vision* (Torralba, Isola, Freeman; visionbook.mit.edu) that the pipeline uses directly. The book does not cover pose estimation itself, so MediaPipe is treated as a learned black box, and the CV work here is everything around it.

**Ch. 19, temporal filters** (`gymeye/filters.py`)
- Every filter is a causal first-order recursive (IIR) low-pass, `y_t = a·x_t + (1−a)·y_{t−1}`, because live feedback cannot use future frames.
- The landmarks use a One-Euro filter, whose cutoff rises with speed: heavy smoothing at rest, less lag during movement. `analyze.py sweep` measures the trade-off directly as jitter (RMS second difference) vs lag (cross-correlation peak).
- Rep turning points come from the sign of the filtered temporal derivative, not from fixed angle thresholds. So a shallow attempt is still recognised and the user is told why it didn't count, instead of it vanishing silently.
- Filters use the phone's capture timestamps, not arrival times, so network jitter doesn't distort `dt`.
- A rep counts the moment its top is reached. The counter tracks the highest angle so far on the way up, including the unsmoothed value, because at ~10 fps the top can fall between frames: a fast push-up's next frame may already be on the way down.
- The phone keeps two frames in flight, encoding the next frame while the server processes the last. Throughput is limited by the round trip and encoding, not by inference: the server alone manages ~125 fps.

**Ch. 39 / 42, camera model and single-view geometry** (`gymeye/geometry.py`)
- Perspective projection does not preserve angles. A 2D knee angle is only faithful when the leg moves in a plane roughly parallel to the image plane. That is why each exercise declares a preferred view and the app checks it.
- The view check uses hysteresis (side-on from 50°, and only lost below 40°) and only updates between reps. Squatting spreads the hip landmarks in the image, which lowers the apparent yaw mid-rep even though the stance hasn't changed.
- Body yaw (0° faces the camera, 90° is side-on) comes from foreshortening. Under a near-orthographic camera, the image width of the shoulders and hips shrinks with |cos yaw| while torso length doesn't, so `yaw = arccos(ratio / 0.5)`; 0.5 is the ratio measured for a person facing the camera. It ignores the head, so looking at the screen while side-on still reads as side-on. MediaPipe's learned 3D depth is shown alongside for comparison (debug HUD); it drifts towards "frontal" whenever the face is visible.
- Every angle is computed from both the 2D pixel landmarks and MediaPipe's 3D world landmarks. The debug HUD and the plots show the difference.
- Angles are measured in pixels, not normalised coordinates, which scale x and y differently in a non-square frame.
- Fixed offsets: features listed in an exercise's `calibrated` (e.g. foot pitch) are measured relative to their own value while the user stands still at the top. This cancels a tilted stand and landmark placement together. Estimating the floor from the heel→toe line was tried and rejected: MediaPipe's heel point sits above the sole, so that line isn't parallel to the floor, and on real recordings it drifted to a −12° "tilt" and triggered false heel warnings. Baselines reset whenever the tracked side of the body switches.
- Heel raise is measured as the tilt of the heel→toe line relative to standing, and must hold for 0.4 s.
  - Across the labelled squats, real lifts held at least 11.4° for 0.4 s, and flat heels held at most 8.9°, so the threshold is 10°.
  - One exception: in a full-depth squat (hip well below the knee), MediaPipe's heel point slides up the back of the shoe as the ankle bends, and reads exactly like a lift (clip 6771, first rep).
  - Heel height, ankle height above the toe, and ankle angle were also tried; none separates that case either. It's recorded as a known false cue in the labels.

**Ch. 47, 3D motion and its 2D projection**
- Image displacement scales with f/Z, so every distance threshold is divided by the user's torso length in pixels and works at any distance from the camera.
- Motion towards the camera shows up only as small changes in scale. That is another reason for the side-on view: squat and push-up motion then lies in the image plane.

**Occlusion** (`in_frame_visibility`, `extract_features` and `body_yaw` in `gymeye/geometry.py`; setup checks in `gymeye/analysis.py`)
- MediaPipe always returns all 33 landmarks, guessing the hidden ones, and often reports them as "visible": up to 0.8 for ankles outside the frame, and 0.9–1.0 for shoulders hidden behind a bag. So visibility alone isn't trusted:
  - Landmarks outside the image count as not visible.
  - Reps are counted as long as the joints of the counting angle are visible: shoulder, elbow and wrist for push-ups; hip, knee and ankle for squats. Other missing parts give a small "Can't see your ankle, knee: 3 form checks off" note instead of blocking. The checks that depend on them are skipped.
  - Hip sag and body line extrapolate a hidden ankle one thigh-length beyond the knee (straight leg, shin ≈ thigh), so they keep working with the feet out of frame.
  - The side-on check judges shoulders and hips separately and takes the more side-on reading. A girdle hidden behind an object is guessed too wide, never too narrow.
- Distance and view, and missing counting joints, are only checked between reps. A joint briefly hidden mid-rep just skips those frames. Faults only count once a rep is deep enough to count, so piking up to stand after push-ups isn't flagged.
- Tracking dropouts: the first 0.2 s after MediaPipe re-finds a person isn't used for counting, because angles jump while it works from a fresh detection. A rep whose bottom fell in a dropout isn't called shallow, since its depth wasn't seen.
- Bone-length consistency was tried as a way to spot guessed landmarks and rejected: arm lengths vary just as much when the arms are raised and foreshortened as when they're hidden.
- **Real clips:** nine hand-labelled clips in `occulsion_recordsings/labels.csv` cover:
  - feet or legs out of frame;
  - a tote bag hiding the arms and head;
  - a bag behind the head.

  Videos are git-ignored; their landmark recordings are in `tests/data/occlusion/`. Re-run with `uv run tools/analyze.py eval occulsion_recordsings/labels.csv`.

  | | Before | After |
  |---|---|---|
  | Exact rep counts | 78% | 100% |
  | "Go lower" precision | 0.67 | 1.00 |
  | Setup messages during sets | 26% of frames | 0% (worst clip 4%) |

  Heel and knee cues stayed perfect.
- **Generated occlusions:** `tools/occlude.py` draws occluders onto the pixels of clean, labelled clips and re-runs MediaPipe, so the model's real behaviour is captured against a known right answer. Occluders are:
  - frame crops;
  - a fixed box (a chair in front of the shins);
  - boxes or a plate-like disc that follow a joint (hips, face, hands, a bag at the chest).

  The variants are listed in `tests/data/occlusion/generated/variants.json`, and each is a test. A faster test also slides the frame edge across a clean push-up set in landmark space: reps must hold while the arms and hips are in view, and none may appear once they aren't.
- **Known limits** (strict expected failures in the tests): MediaPipe finds people by their face and upper body.
  - With the head out of frame it loses the person in a quarter of frames, and a rep is missed.
  - With only the face hidden, the arm landmarks turn erratic.
  - How much a hidden head matters varies by person. The same plate-over-head occluder lost one person in 55% of frames but the other in none.

  The app fails safe in these cases: it may miss reps but never invents them.
- **Model and confidence settings:** tried on all 17 clips.

  | Setting | Exact reps |
  |---|---|
  | full @0.5 (default) | 14 / 17 |
  | full @0.1 | 13 / 17 |
  | heavy @0.1 | 7 / 17 |

  Lowering the confidence threshold keeps more frames but lets through poses unreliable enough to break clips that otherwise pass. The heavy model (52 ms per frame, against 12 ms) loses almost no frames, but its visibility scores are calibrated differently: it calls clearly visible knees and ankles hidden. Both are flags: `--model` and `--confidence` on the server and `tools/analyze.py`.

**Inter-subject variation**
- How far forward a good squat leans depends on build. One person (thighs 0.82 torso lengths long) leaned 48–52° in good reps. Another (0.73) leaned 17–30°, and 40° was a visible fault for them.
- Neither a fixed angle nor geometric alternatives separated the two: torso-parallel-to-shin, and shoulders over the midfoot. The second person's good reps were geometrically as far forward as the first person's bad one.
- So torso lean is judged against the person's own typical rep (the median peak of their earlier reps, plus 12°), with an absolute 60° cap from the first rep. The cost: someone who always leans too far is only caught by the cap.

**Ch. 35, data bias and shift**
- The pose model's training distribution is mostly upright people. Horizontal bodies (push-ups), floor-level cameras, low light and loose clothing all lower landmark visibility.
- Features and rules are therefore gated on visibility, and occluded landmarks hold their last trusted estimate instead of using the model's guess.
- Evaluate on clips from several people, rooms and camera placements, not just your own, or the reported accuracy is biased.
- Privacy: frames are processed in memory and discarded. Only landmarks are stored, and only while recording.

## Tests

```sh
uv run pytest
```

Synthetic side-on stick figures (`tests/synthetic.py`) drive the full analysis pipeline, covering:
- good and shallow squats
- forward lean
- heel lift
- good push-ups and sagging hips

They also exercise the filters, the rep state machine (noise, twitches, missing lockout) and exercise discovery.
