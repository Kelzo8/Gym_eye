# GymEye UX performance report

## Scope and test environment

This report evaluates three UX metrics for GymEye:

1. Visual feedback responsiveness
2. Exercise-switching effort
3. Application/server readiness

Testing was performed on the GymEye laptop server using the project virtual environment and the Tailscale HTTPS route.

| Item | Tested configuration |
|---|---|
| Device | MacBook Air running GymEye |
| Browser route | Chrome via Tailscale HTTPS |
| URL | `https://jamess-macbook-air-1855.tail23f081.ts.net/` |
| Server | `127.0.0.1:8080`, exposed with Tailscale Serve |
| Python | 3.13 virtual environment (`.venv`) |
| Pose model | MediaPipe `lite` |
| Frame-size setting | 480 px equivalent JPEG input, quality 0.70 |
| Automated test command | `.venv/bin/python -m pytest -q` |

## Results summary

| Metric | Result | Evidence |
|---|---:|---|
| Automated regression tests | **38 passed** | Pytest completed in **12.93 s** |
| Home page, local HTTP | **0.000897 s** | HTTP 200 from `127.0.0.1:8080` |
| Exercise API, local HTTP | **0.000707 s** | HTTP 200 from `/api/exercises` |
| Home page, Tailscale HTTPS | **0.028442 s** | HTTP 200; repeat request after TLS setup |
| First Tailscale HTTPS request | **0.340951 s** | HTTP 200; includes initial connection/TLS overhead |
| Live frame-feedback round trip | **15.21 ms median** | 10 measured WSS samples; range **10.55–16.64 ms** |
| Server JPEG decode | **0.30 ms median** | 10 measured frame samples |
| MediaPipe inference | **13.55 ms median** | 10 measured frame samples |
| Analysis stage | **0.00 ms median** | 10 measured frame samples, rounded to 0.1 ms |
| Exercise-switching effort | **3 taps** | Back → choose another exercise → Start camera |

## Metric 1 — Visual feedback responsiveness

The live frame-feedback measurement used the real Tailscale WebSocket endpoint, the same binary message format as the client, a 480 px-equivalent JPEG, and the `lite` pose model. Ten post-warm-up samples were recorded:

```text
10.55, 12.62, 13.74, 13.72, 15.47,
16.58, 15.57, 16.64, 15.59, 14.95 ms
```

Results: **15.21 ms median**, **10.55 ms minimum**, **16.64 ms maximum**. The server-stage medians were **0.30 ms decode**, **13.55 ms inference**, and **0.00 ms analysis** after rounding to 0.1 ms. The result-to-screen paint adds browser scheduling time; on a 60 Hz display, the next `requestAnimationFrame` can add up to approximately **16.67 ms**. Therefore the measured frame round trip is not a claim of exact photon-to-photon screen latency, but it is the observed live processing and transport latency for the application path.

## Metric 2 — Exercise-switching effort

From an active exercise session, the shortest normal path to another active exercise session is:

1. Tap **Back**.
2. Tap the next exercise card.
3. Tap **Start camera**.

The measured interaction cost is therefore **3 taps**. From the home screen, selecting an exercise and starting it requires **2 taps**.

## Metric 3 — Application/server readiness

The automated and smoke tests produced the following objective results:

- **38/38 tests passed**.
- The MediaPipe lite model downloaded successfully.
- The GymEye server started on port 8080.
- The local home page returned HTTP 200 in **0.000897 s**.
- The local exercise API returned HTTP 200 in **0.000707 s**.
- The Tailscale HTTPS page returned HTTP 200 in **0.028442 s** after the initial TLS request.

These are server and route readiness measurements. They do not include browser camera permission, webcam capture, pose rendering, or human-perceived startup time.

## Conclusion

GymEye passed all automated tests and was reachable through the configured Tailscale HTTPS route. The measured exercise-navigation cost is **3 taps** from one active session to the next. The live frame-feedback path measured **15.21 ms median** across 10 samples, with a **10.55–16.64 ms** range. MediaPipe inference was the dominant measured stage at **13.55 ms median**. These figures are based on the laptop/Tailscale test configuration stated above.
