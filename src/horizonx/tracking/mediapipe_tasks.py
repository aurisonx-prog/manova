"""MediaPipe Tasks backend (HandLandmarker): the supported MediaPipe API.

The class lookups go through `_load_api` so that renamed or moved symbols in
future MediaPipe releases only need a fix in one place.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from horizonx.config import TrackingConfig
from horizonx.core.types import HandObservation, TrackingResult
from horizonx.tracking.base import TrackerError, swap_label


def _load_api() -> tuple[Any, Any, Any, Any]:
    try:
        import mediapipe as mp
        from mediapipe.tasks.python import vision
    except ImportError as exc:
        raise TrackerError(f"MediaPipe Tasks API unavailable: {exc}") from exc
    base_options = getattr(getattr(mp, "tasks", None), "BaseOptions", None)
    if base_options is None:
        from mediapipe.tasks.python.core.base_options import BaseOptions as base_options
    running_mode = getattr(vision, "RunningMode", None)
    if running_mode is None:
        from mediapipe.tasks.python.vision.core.vision_task_running_mode import (
            VisionTaskRunningMode as running_mode,
        )
    return mp, vision, base_options, running_mode


class MediaPipeTasksTracker:
    name = "mediapipe-tasks"

    def __init__(self, model_path: Path, cfg: TrackingConfig, running_mode: str = "video") -> None:
        mp, vision, base_options, modes = _load_api()
        self._mp = mp
        self._video = running_mode == "video"
        try:
            model = Path(model_path).read_bytes()  # a buffer avoids path encoding issues on Windows
        except OSError as exc:
            raise TrackerError(f"Cannot read model file {model_path}: {exc}") from exc
        options = vision.HandLandmarkerOptions(
            base_options=base_options(model_asset_buffer=model),
            running_mode=modes.VIDEO if self._video else modes.IMAGE,
            num_hands=cfg.max_hands,
            min_hand_detection_confidence=cfg.min_detection,
            min_hand_presence_confidence=cfg.min_presence,
            min_tracking_confidence=cfg.min_tracking,
        )
        self._landmarker = vision.HandLandmarker.create_from_options(options)
        self._swap = cfg.swap_handedness
        self._last_ms = -1

    def process(self, frame_bgr: np.ndarray, t: float) -> TrackingResult:
        import cv2

        h, w = frame_bgr.shape[:2]
        rgb = np.ascontiguousarray(cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB))
        image = self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=rgb)
        if self._video:
            ms = max(int(t * 1000), self._last_ms + 1)  # timestamps must strictly increase
            self._last_ms = ms
            result = self._landmarker.detect_for_video(image, ms)
        else:
            result = self._landmarker.detect(image)
        return TrackingResult(t, (w, h), tuple(self._convert(result)))

    def _convert(self, result: Any) -> list[HandObservation]:
        hands: list[HandObservation] = []
        worlds = result.hand_world_landmarks or []
        labels = result.handedness or []
        for i, points in enumerate(result.hand_landmarks or []):
            lm = np.array([[p.x, p.y, p.z] for p in points], dtype=np.float32)
            world = np.array([[p.x, p.y, p.z] for p in worlds[i]], dtype=np.float32) if i < len(worlds) else None
            label, score = "Unknown", 1.0
            if i < len(labels) and labels[i]:
                category = labels[i][0]
                label = category.category_name or category.display_name or "Unknown"
                score = float(category.score)
            hands.append(HandObservation(lm, world, swap_label(label) if self._swap else label, score))
        return hands

    def close(self) -> None:
        self._landmarker.close()
