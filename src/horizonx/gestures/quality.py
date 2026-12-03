"""Tracking quality hints for onboarding screens: "come closer", "move away from the edge"."""

from __future__ import annotations

from horizonx.config import QualityConfig
from horizonx.gestures.recognizer import HandState

HINTS = ("too_far", "too_close", "near_edge", "low_confidence")


def hand_hints(state: HandState, score: float, cfg: QualityConfig) -> list[str]:
    hints: list[str] = []
    if state.hand_size > 0:
        if state.hand_size < cfg.too_far:
            hints.append("too_far")
        elif state.hand_size > cfg.too_close:
            hints.append("too_close")
    position = state.raw_position
    if position is not None and min(position[0], 1 - position[0], position[1], 1 - position[1]) < cfg.edge_margin:
        hints.append("near_edge")
    if score < cfg.min_score:
        hints.append("low_confidence")
    return hints
