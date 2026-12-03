"""Legacy `mp.solutions.hands` backend, kept as a fallback only.

Google stopped supporting the legacy solutions in 2023 and recent MediaPipe
releases no longer ship them, which is why the 2022 prototype breaks on a fresh
install. Prefer the Tasks backend.
"""

from __future__ import annotations

import numpy as np

from horizonx.config import TrackingConfig
from horizonx.core.types import HandObservation, TrackingResult
from horizonx.tracking.base import TrackerError, swap_label


def legacy_available() -> bool:
    try:
        import mediapipe as mp
    except ImportError:
        return False
    return hasattr(mp, "solutions") and hasattr(mp.solutions, "hands")


class MediaPipeLegacyTracker:
    name = "mediapipe-legacy"

    def __init__(self, cfg: TrackingConfig, static_image: bool = False) -> None:
        if not legacy_available():
            raise TrackerError("This MediaPipe version has no legacy 'solutions' API")
        import mediapipe as mp

        self._hands = mp.solutions.hands.Hands(
            static_image_mode=static_image,
            max_num_hands=cfg.max_hands,
            model_complexity=1,
            min_detection_confidence=cfg.min_detection,
            min_tracking_confidence=cfg.min_tracking,
        )
        self._swap = cfg.swap_handedness

    def process(self, frame_bgr: np.ndarray, t: float) -> TrackingResult:
        import cv2

        h, w = frame_bgr.shape[:2]
        res = self._hands.process(cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB))
        worlds = res.multi_hand_world_landmarks or []
        labels = res.multi_handedness or []
        hands = []
        for i, points in enumerate(res.multi_hand_landmarks or []):
            lm = np.array([[p.x, p.y, p.z] for p in points.landmark], dtype=np.float32)
            world = (
                np.array([[p.x, p.y, p.z] for p in worlds[i].landmark], dtype=np.float32)
                if i < len(worlds)
                else None
            )
            label, score = "Unknown", 1.0
            if i < len(labels):
                category = labels[i].classification[0]
                label, score = category.label, float(category.score)
            hands.append(HandObservation(lm, world, swap_label(label) if self._swap else label, score))
        return TrackingResult(t, (w, h), tuple(hands))

    def close(self) -> None:
        self._hands.close()
