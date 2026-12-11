"""Generate occluded versions of clean, labelled clips and record what MediaPipe sees in them.

  uv run tools/occlude.py                       # all variants in tests/data/occlusion/generated/variants.json
  uv run tools/occlude.py pushup_hips_hidden    # just these
  uv run tools/occlude.py --preview out/        # also save a contact sheet of each occluded clip

Occluders are drawn onto the pixels before pose estimation, so the recordings capture the model's
real behaviour (including its confident guesses for hidden joints), while the right answer is known
from the clean clip. Tests replay the recordings, so they need neither the videos nor the model.
"""

from __future__ import annotations

import argparse
import gzip
import json
import shutil
from pathlib import Path

import cv2
import numpy as np

from gymeye.pose import IDX, Pose, PoseEstimator
from gymeye.session import Recorder

ROOT = Path(__file__).resolve().parent.parent
GENERATED = ROOT / "tests" / "data" / "occlusion" / "generated"
VIDEOS = ROOT / "occulsion_recordsings"
MAX_WIDTH = 640  # match what the phone streams
OCCLUDER_GREY = (128, 128, 128)
PLATE_BLACK = (35, 35, 35)


def _visible_side(pose: Pose) -> str:
    left = pose.visibility[[IDX["left_shoulder"], IDX["left_hip"]]].sum()
    right = pose.visibility[[IDX["right_shoulder"], IDX["right_hip"]]].sum()
    return "left" if left >= right else "right"


def _torso_px(pose: Pose, side: str) -> float:
    px = pose.pixels()
    return float(np.linalg.norm(px[IDX[f"{side}_shoulder"]] - px[IDX[f"{side}_hip"]]))


class Occluder:
    """Applies one occluder spec to frames. `follow` occluders track a joint found in the clean frame."""

    def __init__(self, spec: dict) -> None:
        self.spec = spec
        self.centre: np.ndarray | None = None
        self.torso: float | None = None

    def __call__(self, frame: np.ndarray, clean: Pose | None) -> np.ndarray:
        s, (h, w) = self.spec, frame.shape[:2]
        if s["kind"] == "crop":
            x1 = int(w * s.get("right", 1.0))
            y0 = int(h * s.get("top", 0.0))
            return np.ascontiguousarray(frame[y0:, :x1])
        out = frame.copy()
        if s["kind"] == "box":
            cv2.rectangle(out, (int(w * s["x0"]), int(h * s["y0"])), (int(w * s["x1"]), int(h * s["y1"])),
                          OCCLUDER_GREY, -1)
            return out
        # follow: keep the last known position when the clean frame has no pose
        if clean is not None:
            side = _visible_side(clean)
            torso = _torso_px(clean, side)
            self.torso = torso if self.torso is None else 0.8 * self.torso + 0.2 * torso
            dx, dy = s.get("offset", (0.0, 0.0))
            self.centre = clean.pixels()[IDX[f"{side}_{s['joint']}"]] + np.array([dx, dy]) * self.torso
        if self.centre is None:
            return out
        half = s["size"] * self.torso
        cx, cy = self.centre
        if s["shape"] == "disc":
            cv2.circle(out, (int(cx), int(cy)), int(half), PLATE_BLACK, -1, cv2.LINE_AA)
        else:
            cv2.rectangle(out, (int(cx - half), int(cy - half)), (int(cx + half), int(cy + half)), OCCLUDER_GREY, -1)
        return out


def generate(variant: dict, videos: Path, preview: Path | None) -> Path:
    cap = cv2.VideoCapture(str(videos / variant["source"]))
    if not cap.isOpened():
        raise SystemExit(f"cannot open {videos / variant['source']}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    clean_model, occluded_model = PoseEstimator(), PoseEstimator()
    occluder = Occluder(variant["occluder"])
    out = GENERATED / f"{variant['name']}.jsonl"
    recorder = Recorder(out, variant["exercise"], source=f"{variant['source']} + {variant['occluder']}")
    sheet, index = [], 0
    try:
        while True:
            ok, bgr = cap.read()
            if not ok:
                break
            if bgr.shape[1] > MAX_WIDTH:
                bgr = cv2.resize(bgr, (MAX_WIDTH, round(bgr.shape[0] * MAX_WIDTH / bgr.shape[1])), interpolation=cv2.INTER_AREA)
            t = index / fps
            clean = clean_model.detect(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB), t * 1000)
            occluded = occluder(bgr, clean)
            pose = occluded_model.detect(cv2.cvtColor(occluded, cv2.COLOR_BGR2RGB), t * 1000)
            recorder.write(t, pose, {"reps": 0, "events": []})
            if preview is not None and index % int(round(fps)) == 0:
                sheet.append(cv2.resize(occluded, (160, round(160 * occluded.shape[0] / occluded.shape[1]))))
            index += 1
    finally:
        recorder.close()
        clean_model.close()
        occluded_model.close()
        cap.release()
    with out.open("rb") as src, gzip.open(out.with_suffix(".jsonl.gz"), "wb", compresslevel=9) as dst:
        shutil.copyfileobj(src, dst)
    out.unlink()
    if preview is not None and sheet:
        height = max(t.shape[0] for t in sheet)
        tiles = [cv2.copyMakeBorder(t, 0, height - t.shape[0], 0, 4, cv2.BORDER_CONSTANT) for t in sheet]
        cv2.imwrite(str(preview / f"{variant['name']}.jpg"), np.hstack(tiles))
    return out.with_suffix(".jsonl.gz")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("names", nargs="*", help="variants to generate (default: all)")
    parser.add_argument("--videos", type=Path, default=VIDEOS, help="folder with the source clips")
    parser.add_argument("--preview", type=Path, help="save a contact sheet of each occluded clip here")
    args = parser.parse_args()

    variants = json.loads((GENERATED / "variants.json").read_text())["variants"]
    unknown = set(args.names) - {v["name"] for v in variants}
    if unknown:
        raise SystemExit(f"unknown variants: {', '.join(sorted(unknown))}")
    if args.preview:
        args.preview.mkdir(parents=True, exist_ok=True)
    for variant in variants:
        if args.names and variant["name"] not in args.names:
            continue
        path = generate(variant, args.videos, args.preview)
        print(f"{variant['name']:<26} → {path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
