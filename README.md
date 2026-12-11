# GymEye

GymEye is a computer-vision exercise coach that runs in your phone's browser. Prop the phone on a stand, pick an exercise, and it counts your reps and gives live feedback on your form, on screen and out loud.

The phone streams its camera to a small Python server on your computer, which runs [MediaPipe Pose](https://ai.google.dev/edge/mediapipe/solutions/vision/pose_landmarker) and an analysis pipeline built for this project. That pipeline handles smoothing, joint angles, rep counting, form rules and occlusion. It was built for a university computer vision project.

## Features

- Rep counting for squats and push-ups, with "not counted" for reps that aren't deep enough
- Live form cues (heels lifting, leaning forward, hips sagging, knees on the floor and more), shown and spoken
- Handles parts of the body being out of frame or hidden behind objects
- Session summary after each set, and a recordings viewer with skeleton playback and angle charts
- Exercises defined as plain JSON files: add, edit, import and export them from the app
- Works as a home-screen app on iPhone, in portrait or landscape

## Requirements

- A Mac with [uv](https://docs.astral.sh/uv/). uv installs Python 3.12 and all dependencies; spoken cues use macOS's `say`.
- [Tailscale](https://tailscale.com/) on the Mac and the phone. Browsers only allow camera access over HTTPS, which `tailscale serve` provides.
- A phone with a modern browser (developed with Safari on iPhone).

## Getting started

```sh
git clone git@github.com:Kelzo8/Gym_eye.git
cd Gym_eye
uv sync
uv run server.py
```

The pose model downloads on first run. In another terminal, expose the server to your tailnet over HTTPS:

```sh
tailscale serve --bg 8080
```

Open the address the server prints (`https://<machine>.<tailnet>.ts.net/`) on your phone. In Safari, Share → Add to Home Screen installs it as an app.

### Server options

| Option | Default | |
|---|---|---|
| `--port` | `8080` | Port to listen on (use the same one in `tailscale serve`) |
| `--model` | `full` | Pose model: `lite` (fastest), `full` or `heavy` |
| `--confidence` | `0.5` | Pose detection threshold; lower keeps tracking partly hidden people but is less reliable |

## Usage

1. Pick an exercise on the home page and read its setup hint. Most exercises want the phone side-on to you, with your whole body in frame.
2. Press **Start**. The app counts reps and gives cues as you go; **Stop** shows a summary of the set.
3. Press **Record** during a set to save it, then open **Recordings** on the home page to replay it.

**+ Add new** and **Manage** on the home page create, import, edit, export and delete exercises. See [docs/exercise-format.md](docs/exercise-format.md) for the file format.

## Development

```sh
uv run pytest                                                  # tests
uv run tools/analyze.py run clip.mp4 --exercise squat --plot   # analyse a video file
uv run tools/analyze.py eval occulsion_recordsings/labels.csv  # score labelled clips
uv run tools/occlude.py                                        # regenerate synthetic occlusion tests
```

### Project layout

```
server.py         HTTP + WebSocket server
gymeye/           pose estimation, filtering, geometry, rep counting, analysis
exercises/        exercise definitions (JSON)
static/           phone web app
tools/            offline analysis and test-data generation
tests/            tests, with recorded and synthetic test data
docs/             technical notes and the exercise file format
```

## Documentation

- [Technical notes](docs/technical-notes.md): the pipeline and the computer vision behind it, the occlusion evaluation, and known limitations
- [Exercise file format](docs/exercise-format.md)
