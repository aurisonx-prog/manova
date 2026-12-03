"""Per-frame geometric features of a hand, invariant to rotation and distance.

3D world landmarks (meters) are used when the tracker provides them, otherwise
the normalized landmarks are rescaled to isotropic pixel units.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from horizonx.core import landmarks as L
from horizonx.core.types import HandObservation


@dataclass(frozen=True, slots=True)
class HandFeatures:
    reach: dict[str, float]  # long fingers: wrist->tip / wrist->pip (about 1.35 straight, 0.65 curled)
    bend: dict[str, float]  # flexion in degrees: PIP+DIP for long fingers, MCP+IP for the thumb
    thumb_out: float  # thumb tip to index MCP distance, palm units
    thumb_dir: tuple[float, float]  # unit image-space direction thumb MCP -> tip (y points down)
    pinch: dict[str, float]  # thumb tip to "index" / "middle" fingertip distance, palm units
    pinch_base: dict[str, float]  # thumb tip to the same fingers' MCP (base) distance, palm units
    palm: tuple[float, float]  # palm center, normalized image coords
    hand_size: float  # apparent palm length in frame-height units (distance cue)


def _points3d(obs: HandObservation, frame_size: tuple[int, int]) -> np.ndarray:
    if obs.world is not None and obs.world.shape == (L.NUM_LANDMARKS, 3):
        return obs.world.astype(np.float64)
    w, h = frame_size
    lm = obs.landmarks.astype(np.float64)
    return np.column_stack((lm[:, 0] * w, lm[:, 1] * h, lm[:, 2] * w))


def _angle(a: np.ndarray, b: np.ndarray) -> float:
    na, nb = np.linalg.norm(a), np.linalg.norm(b)
    if na < 1e-9 or nb < 1e-9:
        return 0.0
    return float(np.degrees(np.arccos(np.clip(np.dot(a, b) / (na * nb), -1.0, 1.0))))


def _dist(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.linalg.norm(a - b))


def apparent_hand_size(lm: np.ndarray, frame_size: tuple[int, int]) -> float:
    """Palm length in frame-height units, robust to the hand tilting either way."""
    w, h = frame_size
    p = lm[:, :2].astype(np.float64) * np.array([w / h, 1.0])
    length = np.linalg.norm(p[L.WRIST] - p[L.MIDDLE_MCP])
    width = np.linalg.norm(p[L.INDEX_MCP] - p[L.PINKY_MCP])
    return float(max(length, 1.25 * width))


def compute_features(obs: HandObservation, frame_size: tuple[int, int]) -> HandFeatures:
    p = _points3d(obs, frame_size)
    wrist = p[L.WRIST]
    palm_len = max(_dist(wrist, p[L.MIDDLE_MCP]), 1e-9)

    reach: dict[str, float] = {}
    bend: dict[str, float] = {}
    for name in L.LONG_FINGERS:
        mcp, pip, dip, tip = (p[i] for i in L.FINGER_CHAINS[name])
        reach[name] = _dist(wrist, tip) / max(_dist(wrist, pip), 1e-9)
        bend[name] = _angle(pip - mcp, dip - pip) + _angle(dip - pip, tip - dip)
    cmc, mcp, ip, tip = (p[i] for i in L.FINGER_CHAINS["thumb"])
    bend["thumb"] = _angle(mcp - cmc, ip - mcp) + _angle(ip - mcp, tip - ip)

    thumb_out = _dist(tip, p[L.INDEX_MCP]) / palm_len
    pinch = {
        "index": _dist(tip, p[L.INDEX_TIP]) / palm_len,
        "middle": _dist(tip, p[L.MIDDLE_TIP]) / palm_len,
    }

    pinch_base = {
        "index": _dist(tip, p[L.INDEX_MCP]) / palm_len,
        "middle": _dist(tip, p[L.MIDDLE_MCP]) / palm_len,
    }

    lm = obs.landmarks
    w, h = frame_size
    d = np.array(
        [(lm[L.THUMB_TIP, 0] - lm[L.THUMB_MCP, 0]) * w, (lm[L.THUMB_TIP, 1] - lm[L.THUMB_MCP, 1]) * h],
        dtype=np.float64,
    )
    n = float(np.linalg.norm(d))
    thumb_dir = (float(d[0] / n), float(d[1] / n)) if n > 1e-9 else (0.0, 0.0)
    palm = lm[list(L.PALM_POINTS), :2].mean(axis=0)
    return HandFeatures(
        reach=reach,
        bend=bend,
        thumb_out=thumb_out,
        thumb_dir=thumb_dir,
        pinch=pinch,
        pinch_base=pinch_base,
        palm=(float(palm[0]), float(palm[1])),
        hand_size=apparent_hand_size(lm, frame_size),
    )
