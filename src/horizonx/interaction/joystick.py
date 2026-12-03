"""Hand joystick: offset from an anchor becomes D-pad presses with auto-repeat.

Unlike swipes it has no "return stroke" problem and scrolls long TV lists
comfortably: the further the hand, the faster the repeat.
"""

from __future__ import annotations

from horizonx.config import JoystickConfig
from horizonx.core.types import Command


class Joystick:
    def __init__(self, cfg: JoystickConfig) -> None:
        self.cfg = cfg
        self.repeating = False
        self._dir: Command | None = None
        self._next = 0.0

    def reset(self) -> None:
        self._dir = None
        self.repeating = False

    def update(self, t: float, dx: float, dy: float) -> Command | None:
        """dx, dy: offset from the anchor in palm units (x right, y down)."""
        c = self.cfg
        ax, ay = abs(dx), abs(dy)
        magnitude = max(ax, ay)
        if magnitude < c.deadzone:
            self.reset()
            return None
        if self._dir in (Command.LEFT, Command.RIGHT):
            horizontal = ax >= 0.8 * ay  # axis hysteresis avoids flip-flopping on diagonals
        elif self._dir in (Command.UP, Command.DOWN):
            horizontal = ax > 1.25 * ay
        else:
            horizontal = ax >= ay
        if horizontal:
            direction = Command.RIGHT if dx > 0 else Command.LEFT
        else:
            direction = Command.DOWN if dy > 0 else Command.UP
        if direction is not self._dir:
            self._dir = direction
            self.repeating = False
            self._next = t + c.initial_delay_s
            return direction
        if t >= self._next:
            span = max(c.full_range - c.deadzone, 1e-6)
            fraction = min(1.0, (magnitude - c.deadzone) / span)
            self._next = t + c.max_interval_s - fraction * (c.max_interval_s - c.min_interval_s)
            self.repeating = True
            return direction
        return None
