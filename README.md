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

**Recordings** on the home page (`/recordings`) lists every saved set. Opening one gives you:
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

## Adding an exercise

Create one file, `gymeye/exercises/<name>.py`. The new exercise is discovered automatically and appears on the home page.

```python
from ..reps import Phase
from .base import Exercise, Rule

class Lunge(Exercise):
    name = "lunge"
    label = "Lunge"
    setup_hint = "Stand side-on, whole body in frame."
    signal = "knee_angle"          # any feature from geometry.extract_features
    up_threshold, start_min, min_rom = 165, 145, 40
    depth = 100                    # must get below this for the rep to count
    shallow_message = "Go lower: that one didn't count"
    required = ("hip", "knee", "ankle")
    rules = (
        Rule("torso", "Keep your torso upright", lambda c: c["torso_lean"] > 25, joints=("shoulder", "hip")),
    )
```

The parts of a rule:
- `when="frame"` rules run every frame in the listed `phases` and must hold for `hold` seconds. `when="rep"` rules run once per completed rep, with access to `c.rep` (`top`, `bottom`, `end`, `descent_s`, `at_bottom` features).
- `warn` faults stop a rep counting as "good"; `tip`s don't.
- An attempt that drops at least `min_rom` but never gets below `depth` isn't counted. Instead the app shows `shallow_message` and the summary reports it as "not counted".
- Override `ready()` to gate when reps may start (push-ups require a horizontal torso).
- List features in `personal` to track their peak in every rep. A rule can then compare against the person's own typical rep with `c.typical("torso_lean")` (the median of earlier reps), for faults where the normal value depends on build.
- `cooldown` stops a cue repeating within a rep. It resets when a new rep starts, so a fault in a new rep is always reported.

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
- Fixed offsets: some features (`Exercise.calibrated`, e.g. foot pitch) are measured relative to their own value while the user stands still at the top. This cancels a tilted stand and landmark placement together. Estimating the floor from the heel→toe line was tried and rejected: MediaPipe's heel point sits above the sole, so that line isn't parallel to the floor, and on real recordings it drifted to a −12° "tilt" and triggered false heel warnings. Baselines reset whenever the tracked side of the body switches.
- Heel raise is measured as the tilt of the heel→toe line relative to standing, not heel height over torso length. On real recordings, flat heels stayed within ±5° at depth for most frames (brief peaks to 9.5°) while lifted heels held 11–16°, so the threshold is 10°. The height measure overlapped, because the foot is short relative to the torso, so landmark jitter is a large fraction of the signal.

**Ch. 47, 3D motion and its 2D projection**
- Image displacement scales with f/Z, so every distance threshold is divided by the user's torso length in pixels and works at any distance from the camera.
- Motion towards the camera shows up only as small changes in scale. That is another reason for the side-on view: squat and push-up motion then lies in the image plane.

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
