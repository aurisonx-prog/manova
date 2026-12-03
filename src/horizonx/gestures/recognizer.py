"""Temporal layer: debounced poses, hand presence, taps and swipes.

All timing uses the timestamps carried by the frames, never the wall clock, so
a recorded session replays identically at any speed.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass

from horizonx.config import RecognizerConfig
from horizonx.core.types import OPPOSITE, Direction, GestureEvent, GestureType, Pose
from horizonx.gestures.features import HandFeatures
from horizonx.gestures.poses import PINCH_POSES


@dataclass(slots=True)
class HandState:
    """Smoothed view of the tracked hand, consumed by engagement and modes."""

    t: float = 0.0
    present: bool = False  # tracked, short dropouts included
    visible: bool = False  # observed in this very frame
    pose: Pose = Pose.NONE  # debounced pose
    raw_pose: Pose = Pose.NONE
    pose_instance: int = 0  # incremented every time a new pose starts
    pose_since: float = 0.0
    position: tuple[float, float] | None = None  # smoothed palm center, normalized image coords
    raw_position: tuple[float, float] | None = None
    anchor: tuple[float, float] | None = None  # position when the current pose started
    travel: float = 0.0  # max distance from the anchor during the pose, palm units
    hand_size: float = 0.0  # smoothed palm length, frame-height units
    aspect: float = 4 / 3
    handedness: str = ""
    features: HandFeatures | None = None

    @property
    def pose_duration(self) -> float:
        return self.t - self.pose_since if self.pose is not Pose.NONE else 0.0

    def offset(self) -> tuple[float, float]:
        """Displacement from the pose anchor in palm units (x right, y down)."""
        if self.position is None or self.anchor is None or self.hand_size <= 0:
            return (0.0, 0.0)
        return (
            (self.position[0] - self.anchor[0]) * self.aspect / self.hand_size,
            (self.position[1] - self.anchor[1]) / self.hand_size,
        )


class GestureRecognizer:
    POSITION_SMOOTHING = 0.5
    SIZE_SMOOTHING = 0.2

    def __init__(self, cfg: RecognizerConfig) -> None:
        self.cfg = cfg
        self._swipe_poses = frozenset(Pose(p) for p in cfg.swipe_poses)
        self.reset()

    def reset(self) -> None:
        self.state = HandState()
        self._candidate: Pose | None = None
        self._candidate_since = 0.0
        self._last_seen = -math.inf
        self._trail: deque[tuple[float, float, float]] = deque()
        self._swipe_blocked_until = -math.inf
        self._suppressed: Direction | None = None
        self._suppressed_until = -math.inf

    def update(
        self,
        t: float,
        raw_pose: Pose,
        features: HandFeatures | None = None,
        aspect: float | None = None,
        handedness: str = "",
    ) -> tuple[HandState, list[GestureEvent]]:
        st = self.state
        events: list[GestureEvent] = []
        st.t = t
        if aspect:
            st.aspect = aspect
        if features is not None and raw_pose is not Pose.NONE:
            self._observe(t, raw_pose, features, handedness, events)
        else:
            st.visible = False
            st.raw_pose = Pose.NONE
            st.features = None
            if st.present and t - self._last_seen > self.cfg.lost_s:
                self._end_pose(t, events, allow_tap=False)
                st.present = False
                st.pose = Pose.NONE
                st.position = st.raw_position = st.anchor = None
                st.travel = 0.0
                self._candidate = None
                self._trail.clear()
                events.append(GestureEvent(GestureType.HAND_LOST, t))
        return st, events

    def _observe(self, t: float, raw_pose: Pose, f: HandFeatures, handedness: str, events: list[GestureEvent]) -> None:
        st = self.state
        if not st.present:
            events.append(GestureEvent(GestureType.HAND_FOUND, t))
            st.position = None
            st.hand_size = 0.0
        st.present = st.visible = True
        self._last_seen = t
        st.raw_pose = raw_pose
        st.features = f
        st.handedness = handedness
        st.raw_position = f.palm
        if st.position is None:
            st.position = f.palm
        else:
            a = self.POSITION_SMOOTHING
            st.position = (
                st.position[0] + a * (f.palm[0] - st.position[0]),
                st.position[1] + a * (f.palm[1] - st.position[1]),
            )
        if st.hand_size <= 0:
            st.hand_size = f.hand_size
        else:
            st.hand_size += self.SIZE_SMOOTHING * (f.hand_size - st.hand_size)
        self._stabilize(t, raw_pose, events)
        dx, dy = st.offset()
        st.travel = max(st.travel, math.hypot(dx, dy))
        self._detect_swipe(t, events)

    def _stabilize(self, t: float, raw: Pose, events: list[GestureEvent]) -> None:
        st = self.state
        if raw is st.pose:
            self._candidate = None
            return
        if raw is not self._candidate:
            self._candidate, self._candidate_since = raw, t
        fast = raw in PINCH_POSES or st.pose in PINCH_POSES
        needed = self.cfg.pinch_debounce_s if fast else self.cfg.debounce_s
        if t - self._candidate_since >= needed:
            self._end_pose(t, events, allow_tap=True)
            st.pose = raw
            st.pose_since = t
            st.pose_instance += 1
            st.anchor = st.position
            st.travel = 0.0
            self._candidate = None
            events.append(GestureEvent(GestureType.POSE_START, t, pose=raw))

    def _end_pose(self, t: float, events: list[GestureEvent], allow_tap: bool) -> None:
        st = self.state
        if st.pose is Pose.NONE:
            return
        duration = t - st.pose_since
        events.append(GestureEvent(GestureType.POSE_END, t, pose=st.pose, duration=duration))
        if (
            allow_tap
            and st.pose is not Pose.UNKNOWN
            and duration <= self.cfg.tap_max_s
            and st.travel <= self.cfg.tap_max_travel
        ):
            events.append(GestureEvent(GestureType.TAP, t, pose=st.pose, duration=duration))

    def _detect_swipe(self, t: float, events: list[GestureEvent]) -> None:
        st, c, trail = self.state, self.cfg, self._trail
        assert st.position is not None
        trail.append((t, st.position[0], st.position[1]))
        while trail and t - trail[0][0] > c.swipe_window_s:
            trail.popleft()
        if st.pose not in self._swipe_poses or t < self._swipe_blocked_until or len(trail) < 3 or st.hand_size <= 0:
            return
        t0, x0, y0 = trail[0]
        dt = t - t0
        if dt <= 1e-3:
            return
        dx = (st.position[0] - x0) * st.aspect / st.hand_size
        dy = (st.position[1] - y0) / st.hand_size
        dist = math.hypot(dx, dy)
        if dist < c.swipe_min_dist or dist / dt < c.swipe_min_speed:
            return
        if abs(dx) >= c.swipe_axis_ratio * abs(dy):
            direction = Direction.RIGHT if dx > 0 else Direction.LEFT
        elif abs(dy) >= c.swipe_axis_ratio * abs(dx):
            direction = Direction.DOWN if dy > 0 else Direction.UP
        else:
            return
        trail.clear()
        if direction is self._suppressed and t < self._suppressed_until:
            return  # the hand coming back after the previous swipe
        events.append(GestureEvent(GestureType.SWIPE, t, pose=st.pose, direction=direction))
        self._swipe_blocked_until = t + c.swipe_cooldown_s
        self._suppressed = OPPOSITE[direction]
        self._suppressed_until = t + c.swipe_return_suppress_s
