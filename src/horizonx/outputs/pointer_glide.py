"""Moves the cursor at a high fixed rate between the camera's targets.

The camera delivers a pointer position 15 to 30 times per second, so a cursor
moved only on each frame jumps in visible steps. The glide thread slides it
from its current position to the newest target over one frame interval, at
`hz` updates per second: the motion looks continuous and it reaches each
target just as the next one arrives.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

MAX_GLIDE_S = 0.1  # never take longer than this to reach a target
RESNAP_GAP_S = 0.25  # targets further apart than this (hand lost, pause): jump instead of gliding


class PointerGlide:
    def __init__(
        self, move: Callable[[float, float], None], hz: float = 120.0, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._move = move
        self._period = 1.0 / hz
        self._clock = clock
        self._lock = threading.Lock()
        self._from: tuple[float, float] | None = None
        self._to: tuple[float, float] | None = None
        self._t0 = 0.0
        self._interval = 1.0 / 30  # smoothed time between targets
        self._last_target_t: float | None = None
        self._shown: tuple[float, float] | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="pointer-glide", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1)

    def set_target(self, x: float, y: float) -> None:
        now = self._clock()
        with self._lock:
            gap = None if self._last_target_t is None else now - self._last_target_t
            self._last_target_t = now
            if self._to is None or gap is None or gap > RESNAP_GAP_S:
                self._from = self._to = (x, y)
                self._t0 = now
                return
            self._interval += 0.3 * (min(max(gap, 0.004), MAX_GLIDE_S) - self._interval)
            self._from = self._position(now)
            self._to = (x, y)
            self._t0 = now

    def flush(self) -> None:
        """Jump to the latest target now: a click must land exactly there."""
        with self._lock:
            if self._to is None:
                return
            self._from, self._t0 = self._to, self._clock()
            self._show(self._to)

    def tick(self) -> None:
        with self._lock:
            position = self._position(self._clock())
            if position is not None:
                self._show(position)

    def _position(self, now: float) -> tuple[float, float] | None:
        if self._to is None or self._from is None:
            return None
        k = min(1.0, max(0.0, (now - self._t0) / self._interval))
        (x0, y0), (x1, y1) = self._from, self._to
        return x0 + (x1 - x0) * k, y0 + (y1 - y0) * k

    def _show(self, position: tuple[float, float]) -> None:
        if position != self._shown:
            self._shown = position
            self._move(*position)

    def _run(self) -> None:
        while not self._stop.wait(self._period):
            self.tick()
