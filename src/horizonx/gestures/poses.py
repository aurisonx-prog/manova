"""Static pose classifier: rotation-invariant rules on HandFeatures.

Replaces the 2022 "fingertip above its joint" test, which only worked with an
upright hand and depended on which hand was used for the thumb.
"""

from __future__ import annotations

from horizonx.config import PoseConfig
from horizonx.core.landmarks import LONG_FINGERS
from horizonx.core.types import Pose
from horizonx.gestures.features import HandFeatures

PINCH_POSES = frozenset({Pose.PINCH, Pose.PINCH_MIDDLE})


class PoseClassifier:
    def __init__(self, cfg: PoseConfig) -> None:
        self.cfg = cfg
        self._pinch: Pose | None = None  # hysteresis state

    def reset(self) -> None:
        self._pinch = None

    def finger_states(self, f: HandFeatures) -> dict[str, bool | None]:
        """True = extended, False = curled, None = in between."""
        c = self.cfg
        states: dict[str, bool | None] = {}
        for name in LONG_FINGERS:
            reach, bend = f.reach[name], f.bend[name]
            if reach >= c.extended_reach and bend <= c.extended_bend:
                states[name] = True
            elif reach <= c.curled_reach:
                states[name] = False
            else:
                states[name] = None
        states["thumb"] = f.bend["thumb"] <= c.thumb_max_bend and f.thumb_out >= c.thumb_out
        return states

    def classify(self, f: HandFeatures | None) -> Pose:
        if f is None:
            self._pinch = None
            return Pose.NONE
        pinch = self._pinch_pose(f)
        if pinch is not None:
            return pinch
        s = self.finger_states(f)
        extended = {n for n in LONG_FINGERS if s[n] is True}
        curled = {n for n in LONG_FINGERS if s[n] is False}
        if len(extended) == 4:
            return Pose.OPEN_PALM
        if len(curled) == 4:
            if not s["thumb"]:
                return Pose.FIST
            if f.thumb_dir[1] <= -self.cfg.thumb_vertical:
                return Pose.THUMB_UP
            if f.thumb_dir[1] >= self.cfg.thumb_vertical:
                return Pose.THUMB_DOWN
            return Pose.UNKNOWN
        if extended == {"index"} and curled == {"middle", "ring", "pinky"}:
            return Pose.POINT
        if extended == {"index", "middle"} and curled == {"ring", "pinky"}:
            return Pose.VICTORY
        if extended == {"index", "pinky"} and curled == {"middle", "ring"}:
            return Pose.ROCK
        return Pose.UNKNOWN

    def _pinch_pose(self, f: HandFeatures) -> Pose | None:
        c = self.cfg

        def touching(finger: str, pose: Pose) -> bool:
            holding = self._pinch is pose
            # reach guard: rejects fists, where the thumb lies near curled fingertips.
            # tip guard: in a real pinch the thumb meets the fingertip, far from the finger's
            # base; a thumb folded under an open hand sits near the base (seen on real data).
            # Both are strict to start a pinch and loose to keep it (hysteresis), or a click
            # breaks in two as soon as the index bends.
            return (
                f.pinch[finger] < (c.pinch_off if holding else c.pinch_on)
                and f.reach[finger] >= (c.pinch_hold_min_reach if holding else c.pinch_min_reach)
                and f.pinch[finger] < (c.pinch_hold_tip_ratio if holding else c.pinch_tip_ratio) * f.pinch_base[finger]
            )

        index = touching("index", Pose.PINCH)
        middle = touching("middle", Pose.PINCH_MIDDLE)
        if index and middle:
            result = Pose.PINCH if f.pinch["index"] <= f.pinch["middle"] else Pose.PINCH_MIDDLE
        elif index:
            result = Pose.PINCH
        elif middle:
            result = Pose.PINCH_MIDDLE
        else:
            result = None
        self._pinch = result
        return result
