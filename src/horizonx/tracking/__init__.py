"""Hand tracking backends and their factory."""

from __future__ import annotations

import logging
from pathlib import Path

from horizonx.config import TrackingConfig
from horizonx.models import default_model_path
from horizonx.tracking.base import HandTracker, TrackerError

log = logging.getLogger(__name__)

__all__ = ["HandTracker", "TrackerError", "create_tracker", "resolve_model_path"]


def resolve_model_path(cfg: TrackingConfig) -> Path:
    return Path(cfg.model_path) if cfg.model_path else default_model_path()


def create_tracker(cfg: TrackingConfig, running_mode: str = "video") -> HandTracker:
    """Tasks backend when the model file exists, legacy API as a fallback."""
    model = resolve_model_path(cfg)
    if cfg.backend in ("auto", "tasks"):
        if model.exists():
            from horizonx.tracking.mediapipe_tasks import MediaPipeTasksTracker

            return MediaPipeTasksTracker(model, cfg, running_mode)
        if cfg.backend == "tasks":
            raise TrackerError(f"Model not found: {model}. Run: horizonx models download")
    from horizonx.tracking.mediapipe_legacy import MediaPipeLegacyTracker, legacy_available

    if cfg.backend in ("auto", "legacy") and legacy_available():
        log.warning("Using the legacy MediaPipe API. Run 'horizonx models download' to use the Tasks backend.")
        return MediaPipeLegacyTracker(cfg, static_image=running_mode == "image")
    raise TrackerError(f"No hand tracker available: model {model} is missing. Run: horizonx models download")
