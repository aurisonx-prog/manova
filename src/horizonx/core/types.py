"""Data types flowing through the pipeline.

    camera frame -> TrackingResult (HandObservation*) -> Pose -> GestureEvent
                 -> Intent (abstract command) -> output sink (PC, TV, ...)
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

import numpy as np


@dataclass(frozen=True, slots=True, eq=False)
class HandObservation:
    """One hand detected in one frame."""

    landmarks: np.ndarray  # (21, 3) normalized image coords; z has roughly the scale of x
    world: np.ndarray | None = None  # (21, 3) metric coords in meters (hand-centered)
    handedness: str = "Unknown"  # "Left" / "Right", from the user's point of view
    score: float = 1.0


@dataclass(frozen=True, slots=True, eq=False)
class TrackingResult:
    """Everything the tracker found in one frame."""

    t: float  # seconds, monotonic clock (or recorded time when replaying)
    frame_size: tuple[int, int]  # (width, height) in pixels
    hands: tuple[HandObservation, ...] = ()


class Pose(StrEnum):
    """Static hand shapes recognized frame by frame."""

    NONE = "none"  # no hand
    UNKNOWN = "unknown"
    OPEN_PALM = "open_palm"
    FIST = "fist"
    POINT = "point"  # index only
    VICTORY = "victory"  # index + middle
    ROCK = "rock"  # index + pinky
    PINCH = "pinch"  # thumb tip touching index tip
    PINCH_MIDDLE = "pinch_middle"  # thumb tip touching middle tip
    THUMB_UP = "thumb_up"
    THUMB_DOWN = "thumb_down"


class GestureType(StrEnum):
    HAND_FOUND = "hand_found"
    HAND_LOST = "hand_lost"
    POSE_START = "pose_start"
    POSE_END = "pose_end"
    TAP = "tap"  # short pose with little movement, emitted when it ends
    SWIPE = "swipe"


class Direction(StrEnum):
    LEFT = "left"
    RIGHT = "right"
    UP = "up"
    DOWN = "down"


OPPOSITE = {
    Direction.LEFT: Direction.RIGHT,
    Direction.RIGHT: Direction.LEFT,
    Direction.UP: Direction.DOWN,
    Direction.DOWN: Direction.UP,
}


@dataclass(frozen=True, slots=True)
class GestureEvent:
    type: GestureType
    t: float
    pose: Pose | None = None
    direction: Direction | None = None
    duration: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"event": self.type.value, "t": round(self.t, 4)}
        if self.pose is not None:
            out["pose"] = self.pose.value
        if self.direction is not None:
            out["direction"] = self.direction.value
        if self.duration:
            out["duration"] = round(self.duration, 3)
        return out


class Command(StrEnum):
    """Device-independent commands. Each output sink translates them."""

    UP = "up"
    DOWN = "down"
    LEFT = "left"
    RIGHT = "right"
    SELECT = "select"
    BACK = "back"
    HOME = "home"
    MENU = "menu"
    PLAY_PAUSE = "play_pause"
    VOLUME_UP = "volume_up"
    VOLUME_DOWN = "volume_down"
    MUTE = "mute"
    NEXT_TRACK = "next_track"
    PREVIOUS_TRACK = "previous_track"
    CLICK = "click"
    RIGHT_CLICK = "right_click"
    DOUBLE_CLICK = "double_click"


class IntentKind(StrEnum):
    POINTER_MOVE = "pointer_move"  # x, y in [0, 1] screen space
    BUTTON_DOWN = "button_down"
    BUTTON_UP = "button_up"
    SCROLL = "scroll"  # x, y in wheel notches (y > 0 scrolls up)
    COMMAND = "command"


@dataclass(frozen=True, slots=True)
class Intent:
    """What the user wants, independent of the device that will execute it."""

    kind: IntentKind
    x: float = 0.0
    y: float = 0.0
    button: str = "left"
    command: Command | None = None
    repeat: bool = False  # produced by auto-repeat (held gesture)

    @staticmethod
    def move(x: float, y: float) -> Intent:
        return Intent(IntentKind.POINTER_MOVE, x=x, y=y)

    @staticmethod
    def down(button: str = "left") -> Intent:
        return Intent(IntentKind.BUTTON_DOWN, button=button)

    @staticmethod
    def up(button: str = "left") -> Intent:
        return Intent(IntentKind.BUTTON_UP, button=button)

    @staticmethod
    def scroll(dx: int, dy: int) -> Intent:
        return Intent(IntentKind.SCROLL, x=dx, y=dy)

    @staticmethod
    def cmd(command: Command, repeat: bool = False) -> Intent:
        return Intent(IntentKind.COMMAND, command=command, repeat=repeat)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": self.kind.value}
        if self.kind is IntentKind.COMMAND and self.command is not None:
            out["command"] = self.command.value
            if self.repeat:
                out["repeat"] = True
        elif self.kind in (IntentKind.BUTTON_DOWN, IntentKind.BUTTON_UP):
            out["button"] = self.button
        else:
            out["x"] = round(float(self.x), 4)
            out["y"] = round(float(self.y), 4)
        return out
