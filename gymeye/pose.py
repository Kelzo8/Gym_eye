"""MediaPipe Pose Landmarker wrapper returning plain numpy arrays."""

from __future__ import annotations

import urllib.request
from dataclasses import dataclass
from pathlib import Path

import mediapipe as mp
import numpy as np
from mediapipe.tasks.python import BaseOptions, vision

LANDMARKS = (
    "nose", "left_eye_inner", "left_eye", "left_eye_outer", "right_eye_inner", "right_eye", "right_eye_outer",
    "left_ear", "right_ear", "mouth_left", "mouth_right",
    "left_shoulder", "right_shoulder", "left_elbow", "right_elbow", "left_wrist", "right_wrist",
    "left_pinky", "right_pinky", "left_index", "right_index", "left_thumb", "right_thumb",
    "left_hip", "right_hip", "left_knee", "right_knee", "left_ankle", "right_ankle",
    "left_heel", "right_heel", "left_foot_index", "right_foot_index",
)
IDX = {name: i for i, name in enumerate(LANDMARKS)}

MODELS_DIR = Path(__file__).resolve().parent.parent / "models"
DEFAULT_MODEL = "full"
# Detection, presence and tracking threshold. Lower values keep tracking people whose face is hidden
# but let unreliable poses through; 0.5 counted reps best across the labelled occlusion clips
DEFAULT_CONFIDENCE = 0.5
MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/pose_landmarker/"
    "pose_landmarker_{v}/float16/latest/pose_landmarker_{v}.task"
)


def ensure_model(variant: str = "full") -> Path:
    path = MODELS_DIR / f"pose_landmarker_{variant}.task"
    if not path.exists():
        MODELS_DIR.mkdir(exist_ok=True)
        print(f"downloading pose_landmarker_{variant} model...")
        tmp = path.with_suffix(".part")
        urllib.request.urlretrieve(MODEL_URL.format(v=variant), tmp)
        tmp.rename(path)
    return path


@dataclass
class Pose:
    """A single person. `image` is normalised [0, 1] with y down; `world` is metres, centred on the hips."""

    image: np.ndarray  # (33, 2)
    world: np.ndarray  # (33, 3)
    visibility: np.ndarray  # (33,)
    size: tuple[int, int]  # frame (width, height) in pixels

    def pixels(self) -> np.ndarray:
        # Normalised coords scale x and y differently, which would distort every angle
        return self.image * np.asarray(self.size, dtype=float)


class PoseEstimator:
    def __init__(self, variant: str = DEFAULT_MODEL, confidence: float = DEFAULT_CONFIDENCE) -> None:
        options = vision.PoseLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=str(ensure_model(variant))),
            running_mode=vision.RunningMode.VIDEO,
            num_poses=1,
            min_pose_detection_confidence=confidence,
            min_pose_presence_confidence=confidence,
            min_tracking_confidence=confidence,
        )
        self._landmarker = vision.PoseLandmarker.create_from_options(options)
        self._last_ts = -1

    def detect(self, rgb: np.ndarray, ts_ms: float) -> Pose | None:
        # VIDEO mode tracks across frames and rejects non-increasing timestamps
        ts = max(int(ts_ms), self._last_ts + 1)
        self._last_ts = ts
        image = mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb))
        result = self._landmarker.detect_for_video(image, ts)
        if not result.pose_landmarks:
            return None
        lms, world = result.pose_landmarks[0], result.pose_world_landmarks[0]
        return Pose(
            image=np.array([[p.x, p.y] for p in lms]),
            world=np.array([[p.x, p.y, p.z] for p in world]),
            visibility=np.array([p.visibility or 0.0 for p in lms]),
            size=(rgb.shape[1], rgb.shape[0]),
        )

    def close(self) -> None:
        self._landmarker.close()
