"""Synthetic hands: anatomically plausible 21-point landmarks for every pose.

Used by the tests (the whole pipeline without a camera, with full control over
rotation, distance and timing) and by `horizonx demo`, which streams a scripted
session over the WebSocket API so the UI can be built without any hardware.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

import numpy as np

from horizonx.core.types import HandObservation, TrackingResult

# Local hand frame in meters: x toward the thumb, y toward the fingers, z out of the palm.
MCP = {"index": (0.022, 0.085, 0.0), "middle": (0.0, 0.088, 0.0), "ring": (-0.020, 0.083, 0.0), "pinky": (-0.038, 0.075, 0.0)}
SEGMENTS = {
    "index": (0.040, 0.024, 0.020),
    "middle": (0.045, 0.028, 0.021),
    "ring": (0.042, 0.026, 0.020),
    "pinky": (0.032, 0.019, 0.018),
}
SPLAY = {"index": 8.0, "middle": 0.0, "ring": -7.0, "pinky": -15.0}
STRAIGHT = (5.0, 5.0, 3.0)  # flexion at MCP, PIP, DIP (degrees)
CURLED = (80.0, 100.0, 70.0)
PINCHING = (35.0, 45.0, 25.0)
NORMAL = np.array([0.0, 0.0, 1.0])
THUMB_CMC = np.array([0.025, 0.020, 0.005])
THUMB_SEGMENTS = (0.040, 0.032, 0.025)

S, C, P = STRAIGHT, CURLED, PINCHING
POSES: dict[str, tuple[dict[str, tuple[float, float, float]], str]] = {
    "open_palm": ({"index": S, "middle": S, "ring": S, "pinky": S}, "out"),
    "fist": ({"index": C, "middle": C, "ring": C, "pinky": C}, "tucked"),
    "point": ({"index": S, "middle": C, "ring": C, "pinky": C}, "tucked"),
    "victory": ({"index": S, "middle": S, "ring": C, "pinky": C}, "tucked"),
    "rock": ({"index": S, "middle": C, "ring": C, "pinky": S}, "tucked"),
    "thumb_up": ({"index": C, "middle": C, "ring": C, "pinky": C}, "up"),
    "thumb_down": ({"index": C, "middle": C, "ring": C, "pinky": C}, "up"),  # rotated 180 degrees
    "pinch": ({"index": P, "middle": S, "ring": S, "pinky": S}, "pinch:index"),
    "pinch_middle": ({"index": S, "middle": P, "ring": S, "pinky": S}, "pinch:middle"),
}
# Hand shapes that are not gestures (a relaxed hand between two gestures).
SHAPES = {
    **POSES,
    "relaxed": ({"index": (20, 25, 10), "middle": (25, 30, 12), "ring": (30, 35, 15), "pinky": (35, 40, 18)}, "out"),
}


def finger_chain(name: str, flex: Sequence[float]) -> list[np.ndarray]:
    splay = math.radians(SPLAY[name])
    base = np.array([math.sin(splay), math.cos(splay), 0.0])
    point = np.array(MCP[name], dtype=float)
    chain = [point.copy()]
    angle = 0.0
    for length, f in zip(SEGMENTS[name], flex):
        angle += math.radians(f)
        point = point + length * (math.cos(angle) * base + math.sin(angle) * NORMAL)
        chain.append(point.copy())
    return chain  # MCP, PIP, DIP, TIP


def _straight_thumb(direction: Sequence[float]) -> list[np.ndarray]:
    d = np.asarray(direction, dtype=float)
    d = d / np.linalg.norm(d)
    chain, point = [THUMB_CMC.copy()], THUMB_CMC.copy()
    for length in THUMB_SEGMENTS:
        point = point + length * d
        chain.append(point.copy())
    return chain


def _thumb_to(target: np.ndarray) -> list[np.ndarray]:
    v = target - THUMB_CMC
    bulge = np.array([0.012, -0.008, 0.010])
    return [THUMB_CMC.copy(), THUMB_CMC + 0.45 * v + bulge, THUMB_CMC + 0.75 * v + 0.5 * bulge, target]


def local_points(pose: str) -> np.ndarray:
    fingers, thumb = SHAPES[pose]
    chains = {name: finger_chain(name, flex) for name, flex in fingers.items()}
    if thumb == "out":
        thumb_chain = _straight_thumb((0.8, 0.6, 0.15))
    elif thumb == "up":
        thumb_chain = _straight_thumb((0.45, 1.0, 0.35))
    elif thumb == "tucked":
        thumb_chain = [THUMB_CMC.copy(), np.array([0.035, 0.050, 0.020]), np.array([0.020, 0.065, 0.040]), np.array([0.0, 0.068, 0.050])]
    else:  # pinch:<finger>
        target = chains[thumb.split(":")[1]][3] + np.array([0.004, -0.004, 0.0])
        thumb_chain = _thumb_to(target)
    points = [np.zeros(3), *thumb_chain]
    for name in ("index", "middle", "ring", "pinky"):
        points.extend(chains[name])
    return np.array(points)


def rotation(roll: float = 0.0, pitch: float = 0.0, yaw: float = 0.0) -> np.ndarray:
    r, p, y = (math.radians(a) for a in (roll, pitch, yaw))
    rz = np.array([[math.cos(r), -math.sin(r), 0], [math.sin(r), math.cos(r), 0], [0, 0, 1]])
    rx = np.array([[1, 0, 0], [0, math.cos(p), -math.sin(p)], [0, math.sin(p), math.cos(p)]])
    ry = np.array([[math.cos(y), 0, math.sin(y)], [0, 1, 0], [-math.sin(y), 0, math.cos(y)]])
    return rz @ rx @ ry


def make_hand(
    pose: str,
    *,
    center: tuple[float, float] = (0.5, 0.55),
    roll: float = 0.0,
    pitch: float = 0.0,
    yaw: float = 0.0,
    scale: float = 1400.0,  # pixels per meter: 1400 = close to a laptop, 350 = across a room
    frame: tuple[int, int] = (640, 480),
    world: bool = True,
    handedness: str = "Right",
) -> HandObservation:
    if pose == "thumb_down":
        roll += 180.0
    pts = local_points(pose) @ rotation(roll, pitch, yaw).T
    w, h = frame
    palm = pts[[0, 5, 9, 13, 17]].mean(axis=0)
    u = center[0] * w + (pts[:, 0] - palm[0]) * scale
    v = center[1] * h - (pts[:, 1] - palm[1]) * scale  # image y points down
    z = -(pts[:, 2] - pts[0, 2]) * scale  # MediaPipe: smaller z = closer to the camera
    landmarks = np.column_stack([u / w, v / h, z / w]).astype(np.float32)
    world_pts = ((pts - pts.mean(axis=0)) * np.array([1.0, -1.0, -1.0])).astype(np.float32) if world else None
    return HandObservation(landmarks, world_pts, handedness, 0.98)


Segment = tuple  # (pose | None, duration_s[, start_center[, end_center]])


def timeline(segments: Sequence[Segment], fps: float = 30.0, frame: tuple[int, int] = (640, 480), **hand: object) -> list[TrackingResult]:
    """Frames for a scripted performance, e.g. [("open_palm", 1.0), ("pinch", 0.2), (None, 0.5)]."""
    results: list[TrackingResult] = []
    t, step = 0.0, 1.0 / fps
    for segment in segments:
        pose, duration = segment[0], segment[1]
        start = segment[2] if len(segment) > 2 else (0.5, 0.55)
        end = segment[3] if len(segment) > 3 else start
        n = max(1, int(round(duration * fps)))
        for i in range(n):
            a = i / max(n - 1, 1)
            center = (start[0] + a * (end[0] - start[0]), start[1] + a * (end[1] - start[1]))
            hands = () if pose is None else (make_hand(pose, center=center, frame=frame, **hand),)  # type: ignore[arg-type]
            results.append(TrackingResult(round(t, 6), frame, hands))
            t += step
    return results


# A scripted session showing every TV gesture (about 14 s); used by `horizonx demo`.
DEMO_SCRIPT: list[Segment] = [
    (None, 0.8),
    ("open_palm", 1.2, (0.65, 0.55)),  # engage
    ("open_palm", 0.2, (0.65, 0.55), (0.2, 0.55)),  # swipe left
    ("open_palm", 0.8, (0.2, 0.55), (0.35, 0.55)),  # slow repositioning (not a swipe)
    ("open_palm", 0.2, (0.35, 0.55), (0.8, 0.55)),  # swipe right
    ("open_palm", 0.8, (0.8, 0.55), (0.5, 0.55)),
    ("point", 0.4, (0.5, 0.55)),  # joystick: point then move up
    ("point", 0.3, (0.5, 0.55), (0.5, 0.35)),
    ("point", 1.0, (0.5, 0.35)),
    ("point", 0.3, (0.5, 0.35), (0.5, 0.55)),
    ("open_palm", 0.5, (0.5, 0.55)),
    ("pinch", 0.2, (0.5, 0.55)),  # quick pinch: select
    ("open_palm", 0.6, (0.5, 0.55)),
    ("victory", 1.0, (0.5, 0.55)),  # hold: play/pause
    ("open_palm", 0.6, (0.5, 0.55)),
    ("thumb_up", 1.2, (0.5, 0.55)),  # hold: volume up, repeated
    ("open_palm", 0.6, (0.5, 0.55)),
    ("fist", 0.9, (0.5, 0.55)),  # hold: back
    ("open_palm", 0.8, (0.5, 0.55)),
    (None, 1.0),
]


def labeled_session(steps: Sequence[Any], fps: float = 30.0, frame: tuple[int, int] = (640, 480)) -> tuple[dict[str, Any], list[Any]]:
    """A synthetic participant following a collection script, labeled like `horizonx collect` output."""
    from horizonx.data.scripts import build_schedule, phase_at
    from horizonx.recording.jsonl import LabeledFrame

    schedule = build_schedule(steps)
    frames: list[LabeledFrame] = []
    for i in range(int(schedule[-1].end * fps)):
        t = i / fps
        phase = phase_at(schedule, t)
        if phase is None:
            break
        hand = _scripted_hand(phase, t - phase.start, frame)
        frames.append(
            LabeledFrame(TrackingResult(round(t, 6), frame, (hand,) if hand else ()), None if phase.prep else phase.step.label, phase.index)
        )
    meta = {"participant": "synthetic", "script": "synthetic", "steps": [s.to_dict() for s in steps]}
    return meta, frames


def _scripted_hand(phase: Any, dt: float, frame: tuple[int, int]) -> HandObservation | None:
    step = phase.step
    if phase.prep:
        return None if step.label == "none" else make_hand("relaxed", frame=frame)
    label = step.label
    if label == "none":
        return None
    if label == "free":
        center = (0.5 + 0.15 * math.sin(2 * math.pi * dt / 5), 0.55 + 0.08 * math.sin(2 * math.pi * dt / 3.3))
        return make_hand("relaxed", center=center, roll=15 * math.sin(dt), frame=frame)
    if label in ("swipe_left", "swipe_right"):
        return make_hand("open_palm", center=(_swipe_x(dt, step.expect, label == "swipe_left"), 0.55), frame=frame)
    if label == "taps":
        k, within = int(dt // 0.8), dt % 0.8
        pinching = k < step.expect and 0.4 <= within < 0.6
        return make_hand("pinch" if pinching else "open_palm", frame=frame)
    roll = yaw = 0.0
    center = (0.5, 0.55)
    if step.motion == "rotate":
        roll, yaw = 35 * math.sin(2 * math.pi * dt / 3), 20 * math.sin(2 * math.pi * dt / 4)
    elif step.motion == "move":
        center = (0.5 + 0.15 * math.sin(2 * math.pi * dt / 3), 0.55 + 0.06 * math.sin(2 * math.pi * dt / 2.2))
    return make_hand(label, center=center, roll=roll, yaw=yaw, frame=frame)


def _swipe_x(dt: float, count: int, leftward: bool) -> float:
    """Rest, fast stroke (0.2 s), rest, slow return (1 s): 1.8 s per swipe."""
    start, end = (0.72, 0.25) if leftward else (0.28, 0.75)
    k, u = int(dt // 1.8), dt % 1.8
    if k >= count or u < 0.3:
        return start
    if u < 0.5:
        return start + (u - 0.3) / 0.2 * (end - start)
    if u < 0.8:
        return end
    return end + (u - 0.8) / 1.0 * (start - end)
