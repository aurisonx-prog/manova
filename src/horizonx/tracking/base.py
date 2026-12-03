"""Tracker interface: one BGR frame in, a TrackingResult out."""

from __future__ import annotations

from typing import Protocol

import numpy as np

from horizonx.core.types import TrackingResult


class TrackerError(RuntimeError):
    """The hand tracker cannot be created or used."""


class HandTracker(Protocol):
    name: str

    def process(self, frame_bgr: np.ndarray, t: float) -> TrackingResult: ...

    def close(self) -> None: ...


def swap_label(label: str) -> str:
    return {"Left": "Right", "Right": "Left"}.get(label, label)
