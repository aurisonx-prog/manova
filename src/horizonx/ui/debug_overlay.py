"""OpenCV debug window for developers: skeleton, pose, state, last command, pointer zone, hints.

Keys: q/Esc quit, p pause, m next mode, e engage/disengage, c calibrate (start, then finish),
s save the current settings (calibrated zone included) to the settings file.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from horizonx.config import MODE_NAMES
from horizonx.core.landmarks import HAND_CONNECTIONS
from horizonx.gestures.quality import hand_hints

GREEN = (80, 200, 80)
GREY = (150, 150, 150)
BLUE = (255, 160, 60)
ORANGE = (40, 160, 230)
WHITE = (240, 240, 240)


class DebugOverlay:
    WINDOW = "HorizonX (debug)"

    def __init__(self) -> None:
        import cv2

        self.cv2 = cv2
        self._shown = False

    def show(self, frame: np.ndarray, engine: Any) -> str | dict[str, Any] | None:
        cv2 = self.cv2
        img = frame.copy()
        h, w = img.shape[:2]
        st = engine.state
        font = cv2.FONT_HERSHEY_SIMPLEX
        if engine.mode.name == "desktop" or engine.calibrating:
            x0, y0, x1, y1 = engine.cfg.pointer.zone
            cv2.rectangle(img, (int(x0 * w), int(y0 * h)), (int(x1 * w), int(y1 * h)), ORANGE, 1)
        hand = engine.last_hand
        if hand is not None:
            pts = [(int(x * w), int(y * h)) for x, y, _ in hand.landmarks]
            color = GREEN if engine.engagement.engaged else GREY
            for a, b in HAND_CONNECTIONS:
                cv2.line(img, pts[a], pts[b], color, 2, cv2.LINE_AA)
            for p in pts:
                cv2.circle(img, p, 3, BLUE, -1, cv2.LINE_AA)
            if st.raw_position is not None:
                cv2.circle(img, (int(st.raw_position[0] * w), int(st.raw_position[1] * h)), 6, ORANGE, -1)
        if engine.paused:
            label = "PAUSE"
        elif engine.calibrating:
            label = "CALIBRATION: balayez la zone confortable puis 'c'"
        elif engine.engagement.engaged:
            label = "ACTIF"
        else:
            label = "veille: paume ouverte 0.6 s pour activer"
        cv2.rectangle(img, (0, 0), (w, 28), (20, 20, 20), -1)
        cv2.putText(img, f"{engine.mode.name} | {label} | {engine.fps:4.1f} fps", (8, 19), font, 0.5, WHITE, 1, cv2.LINE_AA)
        if engine.live_clock:
            timing = f"latence {engine.latency_ms:3.0f} ms (dont suivi {engine.tracking_ms:2.0f} ms)"
            cv2.putText(img, timing, (8, 68), font, 0.45, WHITE, 1, cv2.LINE_AA)
        cv2.putText(img, f"pose: {st.pose.value}", (8, h - 12), font, 0.7, WHITE, 2, cv2.LINE_AA)
        cv2.putText(img, "q quit  p pause  m mode  e engage  c calib  s save", (8, 48), font, 0.45, GREY, 1, cv2.LINE_AA)
        if hand is not None:
            hints = hand_hints(st, float(hand.score), engine.cfg.quality)
            if hints:
                cv2.putText(img, " / ".join(hints), (8, h - 40), font, 0.55, ORANGE, 2, cv2.LINE_AA)
        if engine.last_command is not None and st.t - engine.last_command[1] < 1.0:
            cv2.putText(img, f"> {engine.last_command[0]}", (max(8, w - 220), h - 12), font, 0.7, GREEN, 2, cv2.LINE_AA)
        cv2.imshow(self.WINDOW, img)
        key = cv2.waitKey(1) & 0xFF
        if self._shown and cv2.getWindowProperty(self.WINDOW, cv2.WND_PROP_VISIBLE) < 1:
            return "quit"  # window closed with its X button
        self._shown = True
        return self.key_action(key, engine)

    @staticmethod
    def key_action(key: int, engine: Any) -> str | dict[str, Any] | None:
        if key in (ord("q"), 27):
            return "quit"
        if key == ord("p"):
            return {"type": "toggle_pause"}
        if key == ord("m"):
            names = list(MODE_NAMES)
            return {"type": "set_mode", "mode": names[(names.index(engine.mode.name) + 1) % len(names)]}
        if key == ord("e"):
            return {"type": "disengage" if engine.engagement.engaged else "engage"}
        if key == ord("c"):
            return {"type": "calibrate", "action": "finish" if engine.calibrating else "start"}
        if key == ord("s"):
            return {"type": "save_config"}
        return None

    def close(self) -> None:
        try:
            self.cv2.destroyWindow(self.WINDOW)
        except Exception:
            pass
