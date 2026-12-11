"""Offline analysis: run the pipeline on video files, plot signals, sweep filter parameters, evaluate against labels.

  uv run tools/analyze.py run clip.mp4 --exercise squat        # pose → recordings/<clip>.jsonl, prints reps/feedback
  uv run tools/analyze.py plot recordings/clip.jsonl           # raw vs filtered vs 3D angle, velocity, rep boundaries
  uv run tools/analyze.py sweep recordings/clip.jsonl          # jitter/lag trade-off across One-Euro parameters
  uv run tools/analyze.py eval labels.csv                      # rep-count and fault detection accuracy
"""

from __future__ import annotations

import argparse
import csv
import itertools
from collections import Counter
from pathlib import Path

import numpy as np

from gymeye.analysis import FilterParams
from gymeye.pose import DEFAULT_CONFIDENCE, DEFAULT_MODEL
from gymeye.session import RECORDINGS_DIR, Recorder, read_recording, replay

MAX_WIDTH = 640  # match what the phone streams


def run_video(video: Path, exercise: str, out: Path, model: str = DEFAULT_MODEL,
              confidence: float = DEFAULT_CONFIDENCE) -> Path:
    import cv2

    from gymeye.analysis import Analyzer
    from gymeye import exercises
    from gymeye.pose import PoseEstimator

    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        raise SystemExit(f"cannot open {video}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    estimator = PoseEstimator(model, confidence)
    analyzer = Analyzer(exercises.get(exercise))
    recorder = Recorder(out, exercise, source=str(video))
    frame_idx = 0
    try:
        while True:
            ok, bgr = cap.read()
            if not ok:
                break
            if bgr.shape[1] > MAX_WIDTH:
                bgr = cv2.resize(bgr, (MAX_WIDTH, round(bgr.shape[0] * MAX_WIDTH / bgr.shape[1])), interpolation=cv2.INTER_AREA)
            t = frame_idx / fps
            pose = estimator.detect(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB), t * 1000)
            result = analyzer.update(pose, t)
            recorder.write(t, pose, result)
            for e in result["events"]:
                print(f"{t:7.2f}s  rep {result['reps']:>2}  [{e['severity']}] {e['message']}")
            frame_idx += 1
    finally:
        recorder.close()
        estimator.close()
        cap.release()
    print(f"\n{analyzer.counter.count} reps, {analyzer.good_reps} good, {frame_idx} frames → {out}")
    return out


def _series(results: list[dict], key: str) -> np.ndarray:
    return np.array([np.nan if r.get("signal", {}).get(key) is None else r["signal"][key] for r in results], dtype=float)


def jitter_and_lag(t: np.ndarray, raw: np.ndarray, filtered: np.ndarray, max_lag_s: float = 0.5) -> tuple[float, float]:
    """Jitter: RMS second difference of the filtered signal (deg). Lag: shift (s) that best aligns filtered to raw."""
    ok = ~np.isnan(raw) & ~np.isnan(filtered)
    if ok.sum() < 30:
        return float("nan"), float("nan")
    jitter = float(np.sqrt(np.mean(np.diff(filtered[ok], 2) ** 2)))
    # Resample onto a uniform grid so a sample shift is a fixed time shift
    dt = float(np.median(np.diff(t[ok])))
    grid = np.arange(t[ok][0], t[ok][-1], dt)
    r = np.interp(grid, t[ok], raw[ok]) - np.nanmean(raw[ok])
    f = np.interp(grid, t[ok], filtered[ok]) - np.nanmean(filtered[ok])
    lags = range(int(max_lag_s / dt) + 1)
    scores = [np.dot(r[: len(r) - k], f[k:]) for k in lags]
    return jitter, float(np.argmax(scores) * dt)


def plot(recording: Path, params: FilterParams, out: Path | None) -> None:
    import matplotlib.pyplot as plt

    meta, frames = read_recording(recording)
    results = replay(meta["exercise"], frames, params)
    t = np.array([r["t"] for r in results])
    raw, filtered, world, vel = (_series(results, k) for k in ("raw", "value", "value_3d", "velocity"))
    name = next((r["signal"]["name"] for r in results if "signal" in r), "angle")
    jitter, lag = jitter_and_lag(t, raw, filtered)

    fig, axes = plt.subplots(3, 1, figsize=(12, 9), sharex=True)
    ax = axes[0]
    ax.plot(t, raw, color="0.6", lw=1, label="raw 2D")
    ax.plot(t, filtered, color="tab:green", lw=2, label=f"One-Euro (min_cutoff={params.min_cutoff}, β={params.beta})")
    _mark_reps(ax, results)
    ax.set_ylabel(f"{name} (°)")
    ax.set_title(f"{recording.name}: jitter {jitter:.2f}°, lag {lag * 1000:.0f} ms")
    ax.legend(loc="lower left")

    ax = axes[1]
    ax.plot(t, filtered, color="tab:green", label="2D image angle")
    ax.plot(t, world, color="tab:blue", label="3D world angle")
    ax.set_ylabel(f"{name} (°)")
    ax.set_title("Projection: 2D angle vs MediaPipe 3D world-landmark angle")
    ax.legend(loc="lower left")

    ax = axes[2]
    ax.plot(t, vel, color="tab:purple")
    ax.axhline(0, color="0.8", lw=1)
    ax.set_ylabel("angular velocity (°/s)")
    ax.set_xlabel("time (s)")
    _mark_reps(ax, results, labels=False)

    fig.tight_layout()
    out = out or recording.with_suffix(".png")
    fig.savefig(out, dpi=130)
    print(f"saved {out}")


def _mark_reps(ax, results, labels: bool = True) -> None:
    prev = 0
    for r in results:
        if r["reps"] > prev:
            ax.axvline(r["t"], color="tab:orange", ls="--", lw=1)
            prev = r["reps"]
        if labels:
            for e in r["events"]:
                if e["id"] != "count":
                    ax.annotate(e["id"], (r["t"], ax.get_ylim()[1]), rotation=90, va="top", fontsize=7, color="tab:red")


def sweep(recording: Path) -> None:
    meta, frames = read_recording(recording)
    print(f"{'min_cutoff':>10} {'beta':>6} {'jitter °':>9} {'lag ms':>7} {'reps':>5}")
    for min_cutoff, beta in itertools.product((0.5, 1.0, 1.5, 3.0, 6.0), (0.0, 1.0, 5.0, 20.0)):
        params = FilterParams(min_cutoff=min_cutoff, beta=beta)
        results = replay(meta["exercise"], frames, params)
        t = np.array([r["t"] for r in results])
        jitter, lag = jitter_and_lag(t, _series(results, "raw"), _series(results, "value"))
        print(f"{min_cutoff:>10} {beta:>6} {jitter:>9.3f} {lag * 1000:>7.0f} {results[-1]['reps']:>5}")


def evaluate(labels: Path, model: str, confidence: float) -> None:
    """labels.csv columns: video, exercise, reps, faults (semicolon-separated rule ids expected to fire).

    Also reports setup nags: the share of frames during the set (first rep start to last rep end) that
    showed a setup message, such as "Turn side-on", which would cover the screen mid-set.
    """
    rows = list(csv.DictReader(labels.open()))
    errors, nags, tp, fp, fn = [], [], Counter(), Counter(), Counter()
    for row in rows:
        video = (labels.parent / row["video"]).resolve()
        rec = RECORDINGS_DIR / "eval" / f"{video.stem}.jsonl"
        if not rec.exists():
            run_video(video, row["exercise"], rec, model, confidence)
        meta, frames = read_recording(rec)
        results = replay(row["exercise"], frames)
        reps = results[-1]["reps"] if results else 0
        fired = {e["id"] for r in results for e in r["events"]} - {"count"}
        expected = {f for f in (row.get("faults") or "").split(";") if f}
        for f in fired & expected:
            tp[f] += 1
        for f in fired - expected:
            fp[f] += 1
        for f in expected - fired:
            fn[f] += 1
        errors.append(reps - int(row["reps"]))
        moving = [i for i, r in enumerate(results) if r["phase"] != "top"]
        in_set = results[moving[0]:moving[-1] + 1] if moving else []
        nag = np.mean([bool(r["setup"]["messages"]) for r in in_set]) if in_set else 0.0
        nags.append(nag)
        print(f"{row['video']:<16} reps {reps:>2} / {row['reps']:<2} nag {nag:4.0%}  "
              f"faults fired {sorted(fired)} expected {sorted(expected)}")

    errors = np.array(errors)
    print(f"\nrep count: exact {np.mean(errors == 0):.0%}, MAE {np.mean(np.abs(errors)):.2f} over {len(rows)} clips")
    print(f"setup nags during sets: mean {np.mean(nags):.0%}, worst {np.max(nags):.0%}")
    print(f"{'fault':<16} {'precision':>9} {'recall':>7}")
    for f in sorted(set(tp) | set(fp) | set(fn)):
        p = tp[f] / (tp[f] + fp[f]) if tp[f] + fp[f] else float("nan")
        r = tp[f] / (tp[f] + fn[f]) if tp[f] + fn[f] else float("nan")
        print(f"{f:<16} {p:>9.2f} {r:>7.2f}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("run", help="run pose + analysis on a video file")
    p.add_argument("video", type=Path)
    p.add_argument("--exercise", default="squat")
    p.add_argument("--out", type=Path)
    p.add_argument("--model", default=DEFAULT_MODEL, choices=["lite", "full", "heavy"])
    p.add_argument("--confidence", type=float, default=DEFAULT_CONFIDENCE)
    p.add_argument("--plot", action="store_true")

    p = sub.add_parser("plot", help="plot a recording")
    p.add_argument("recording", type=Path)
    p.add_argument("--min-cutoff", type=float, default=FilterParams.min_cutoff)
    p.add_argument("--beta", type=float, default=FilterParams.beta)
    p.add_argument("--out", type=Path)

    p = sub.add_parser("sweep", help="jitter/lag across filter parameters")
    p.add_argument("recording", type=Path)

    p = sub.add_parser("eval", help="evaluate against a labels CSV")
    p.add_argument("labels", type=Path)
    p.add_argument("--model", default=DEFAULT_MODEL, choices=["lite", "full", "heavy"])
    p.add_argument("--confidence", type=float, default=DEFAULT_CONFIDENCE)

    args = parser.parse_args()
    if args.cmd == "run":
        out = run_video(args.video, args.exercise, args.out or RECORDINGS_DIR / f"{args.video.stem}.jsonl", args.model,
                       args.confidence)
        if args.plot:
            plot(out, FilterParams(), None)
    elif args.cmd == "plot":
        plot(args.recording, FilterParams(min_cutoff=args.min_cutoff, beta=args.beta), args.out)
    elif args.cmd == "sweep":
        sweep(args.recording)
    elif args.cmd == "eval":
        evaluate(args.labels, args.model, args.confidence)


if __name__ == "__main__":
    main()
