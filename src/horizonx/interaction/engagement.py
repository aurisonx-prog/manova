"""Engagement: nothing happens until the user deliberately "wakes" the system.

Fixes the Midas-touch problem of the 2022 prototype, where any hand crossing
the camera could move the mouse or click.
"""

from __future__ import annotations

import math

from horizonx.config import EngagementConfig
from horizonx.core.types import Pose
from horizonx.gestures.recognizer import HandState


class Engagement:
    def __init__(self, cfg: EngagementConfig) -> None:
        self.cfg = cfg
        self._pose = Pose(cfg.pose)
        self.engaged = not cfg.required
        self.consumed_instance: int | None = None  # the pose used to engage triggers nothing else
        self._last_seen = -math.inf

    def update(self, state: HandState) -> str | None:
        """Returns "engaged" or "disengaged" when the state changes."""
        if state.present:
            self._last_seen = state.t
        if not self.cfg.required:
            return None
        if not self.engaged:
            # visible, not just present: a hand leaving the frame must not finish the hold
            if state.visible and state.pose is self._pose and state.pose_duration >= self.cfg.hold_s:
                self.engaged = True
                self.consumed_instance = state.pose_instance
                return "engaged"
        elif state.t - self._last_seen > self.cfg.timeout_s:
            self.engaged = False
            return "disengaged"
        return None

    def force(self, engaged: bool, state: HandState) -> str | None:
        if engaged == self.engaged:
            return None
        self.engaged = engaged
        if engaged:
            self.consumed_instance = state.pose_instance
            self._last_seen = state.t
        return "engaged" if engaged else "disengaged"
