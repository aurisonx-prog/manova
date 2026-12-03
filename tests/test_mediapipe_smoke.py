"""Smoke test of the real MediaPipe backend (skipped until the model is downloaded)."""

import numpy as np
import pytest

from horizonx.config import TrackingConfig
from horizonx.models import default_model_path

pytestmark = pytest.mark.skipif(not default_model_path().exists(), reason="run: horizonx models download")


def test_tasks_tracker_runs_on_an_empty_frame():
    from horizonx.tracking.mediapipe_tasks import MediaPipeTasksTracker

    tracker = MediaPipeTasksTracker(default_model_path(), TrackingConfig(), running_mode="video")
    try:
        frame = np.zeros((480, 640, 3), dtype=np.uint8)
        first = tracker.process(frame, 0.0)
        second = tracker.process(frame, 0.0)  # identical timestamps must not crash MediaPipe
        assert first.hands == () and second.frame_size == (640, 480)
    finally:
        tracker.close()
