"""Desktop mode: an air mouse.

- open palm / point: move the pointer (palm center, stable while pinching)
- pinch thumb+index: left button down, release = button up (click or drag)
- pinch thumb+middle: right click (binding)
- two fingers (victory) + move: scroll joystick
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from horizonx.config import Config
from horizonx.core.types import GestureEvent, GestureType, Intent, Pose
from horizonx.gestures.bindings import Binding
from horizonx.gestures.recognizer import HandState
from horizonx.interaction.modes.base import Mode
from horizonx.interaction.pointer import PointerMapper

POINTER_POSES = frozenset({Pose.OPEN_PALM, Pose.POINT, Pose.PINCH})


class DesktopMode(Mode):
    name = "desktop"

    def __init__(self, cfg: Config, bindings: list[Binding]) -> None:
        super().__init__(cfg, bindings)
        self.pcfg = cfg.pointer
        self.pointer = PointerMapper(cfg.pointer)
        self._pressed = False
        self._dragging = False
        self._freeze_until = -math.inf
        self._scroll = [0.0, 0.0]
        self._last_t: float | None = None
        self._last_pointer: tuple[float, float] | None = None

    @property
    def pointer_position(self) -> tuple[float, float] | None:
        return self._last_pointer

    def set_pointer_zone(self, zone: Sequence[float]) -> None:
        self.pointer.set_zone(zone)

    def continuous(self, st: HandState, events: list[GestureEvent]) -> list[Intent]:
        out: list[Intent] = []
        for ev in events:
            if ev.type is GestureType.POSE_START and ev.pose is Pose.PINCH and not self._pressed:
                self._pressed, self._dragging = True, False
                out.append(Intent.down("left"))
            elif ev.type is GestureType.POSE_END and ev.pose is Pose.PINCH and self._pressed:
                self._pressed = False
                self._freeze_until = ev.t + self.pcfg.release_freeze_s
                out.append(Intent.up("left"))
        dt = 0.0 if self._last_t is None else st.t - self._last_t
        self._last_t = st.t
        if not st.visible or st.raw_position is None:
            return out
        sx, sy = self.pointer.map(st.t, *st.raw_position)  # always fed so the filter never jumps
        if st.pose in POINTER_POSES:
            if self._pressed and not self._dragging and st.travel >= self.pcfg.drag_threshold:
                self._dragging = True
            # a click must land where the cursor was: freeze it while pinching (until a
            # real drag starts) and briefly after release
            frozen = (self._pressed and not self._dragging) or st.t < self._freeze_until
            if not frozen:
                self._last_pointer = (sx, sy)
                out.append(Intent.move(sx, sy))
        if st.pose is Pose.VICTORY:
            out.extend(self._scroll_step(st, dt))
        else:
            self._scroll = [0.0, 0.0]
        return out

    def _scroll_step(self, st: HandState, dt: float) -> list[Intent]:
        if dt <= 0 or dt > 0.25:
            return []
        dx, dy = st.offset()
        horizontal = abs(dx) > abs(dy)
        offset = dx if horizontal else dy
        excess = abs(offset) - self.pcfg.scroll_deadzone
        if excess <= 0:
            self._scroll = [0.0, 0.0]
            return []
        axis = 0 if horizontal else 1
        self._scroll[1 - axis] = 0.0
        self._scroll[axis] += math.copysign(excess * self.pcfg.scroll_gain * dt, offset)
        notches = int(self._scroll[axis])
        if notches == 0:
            return []
        self._scroll[axis] -= notches
        # hand up (dy < 0) scrolls up (wheel y > 0); hand right scrolls right
        return [Intent.scroll(notches, 0) if horizontal else Intent.scroll(0, -notches)]

    def release(self) -> list[Intent]:
        out = super().release()
        if self._pressed:
            self._pressed = False
            out.append(Intent.up("left"))
        self._dragging = False
        self._scroll = [0.0, 0.0]
        return out
