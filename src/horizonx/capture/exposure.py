"""Keeps the camera frame rate up in low light, within fixed bounds.

In a dim room most webcams lengthen their automatic exposure: the image stays
bright but the camera drops from 30 to 8 frames per second, and every
movement lags. Measured on a laptop webcam (DirectShow): auto exposure 8 fps;
fixed exposure -5 (1/32 s) 30 fps but a dark image; the same plus brightness
32, 30 fps and a usable image.

The guard runs on the camera thread and does exactly that, step by step:

1. frame rate below 70 % of the target with auto exposure: switch to the
   longest fixed exposure that still fits the target frame rate;
2. image too dark: raise the driver brightness by steps, up to a maximum.

Every step is logged and kept in `adjustments` for the session logs. The
driver settings outlive the process (other apps would inherit a dark
camera), so `restore()` puts the automatic exposure back.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable
from typing import Any

import numpy as np

log = logging.getLogger(__name__)

FPS_WINDOW_S = 3.0
LOW_FPS_RATIO = 0.7
BRIGHTNESS_STEP = 16.0
BRIGHTNESS_MAX = 64.0
SETTLE_S = 1.0  # let the driver apply a change before measuring again


def exposure_for_fps(fps: float) -> float:
    """Longest DirectShow/MSMF exposure (log2 seconds) that still allows `fps`: 30 -> -5 (1/32 s)."""
    return float(math.floor(math.log2(1.0 / max(fps, 1.0))))


def luma(frame: np.ndarray) -> float:
    small = frame[:: max(1, frame.shape[0] // 48), :: max(1, frame.shape[1] // 64)]
    if small.ndim == 3:
        small = 0.114 * small[..., 0] + 0.587 * small[..., 1] + 0.299 * small[..., 2]
    return float(small.mean())


class FpsGuard:
    def __init__(
        self,
        set_prop: Callable[[int, float], bool],
        get_prop: Callable[[int], float],
        target_fps: float,
        target_brightness: float,
        props: dict[str, int] | None = None,
    ) -> None:
        self._set = set_prop
        self._get = get_prop
        self.target_fps = target_fps
        self.target_brightness = target_brightness
        if props is None:
            import cv2

            props = {
                "auto_exposure": cv2.CAP_PROP_AUTO_EXPOSURE,
                "exposure": cv2.CAP_PROP_EXPOSURE,
                "brightness": cv2.CAP_PROP_BRIGHTNESS,
            }
        self._p = props
        self.state = "watch"  # watch -> brighten -> done
        self.adjustments: list[dict[str, Any]] = []
        self._original_brightness: float | None = None
        self._changed = False
        self._window_start: float | None = None
        self._frames = 0
        self._next_check = 0.0

    def feed(self, t: float, frame: np.ndarray) -> None:
        if self.state == "done":
            return
        if self._window_start is None:
            self._window_start = t
        self._frames += 1
        if self.state == "watch":
            elapsed = t - self._window_start
            if elapsed < FPS_WINDOW_S:
                return
            fps = self._frames / elapsed
            if fps >= LOW_FPS_RATIO * self.target_fps:
                self.state = "done"  # the camera keeps up: leave the driver alone
                return
            self._fix_exposure(fps, t)
        elif self.state == "brighten" and t >= self._next_check:
            self._brighten(luma(frame), t)

    def _fix_exposure(self, fps: float, t: float) -> None:
        exposure = exposure_for_fps(self.target_fps)
        self._original_brightness = self._get(self._p["brightness"])
        self._set(self._p["auto_exposure"], 0.25)
        if not self._set(self._p["exposure"], exposure):
            log.warning("Camera at %.0f fps and its driver refuses a fixed exposure: add light", fps)
            self.state = "done"
            return
        self._changed = True
        self._note(t, "fixed_exposure", fps=round(fps, 1), exposure=exposure)
        log.warning(
            "Camera at %.0f fps instead of %.0f (auto exposure too long for the light): exposure fixed at %g",
            fps, self.target_fps, exposure,
        )
        self.state = "brighten"
        self._next_check = t + SETTLE_S

    def _brighten(self, brightness: float, t: float) -> None:
        current = self._get(self._p["brightness"])
        if brightness >= self.target_brightness or current >= BRIGHTNESS_MAX:
            self._note(t, "settled", luma=round(brightness, 1), brightness=current)
            log.info("Camera image brightness %.0f/255 with driver brightness %g", brightness, current)
            self.state = "done"
            return
        value = min(BRIGHTNESS_MAX, max(current, 0.0) + BRIGHTNESS_STEP)
        if not self._set(self._p["brightness"], value):
            log.info("The camera driver refuses brightness %g: image stays at %.0f/255", value, brightness)
            self.state = "done"
            return
        self._note(t, "brightness", luma=round(brightness, 1), brightness=value)
        self._next_check = t + SETTLE_S

    def _note(self, t: float, action: str, **values: Any) -> None:
        self.adjustments.append({"t": round(t, 2), "action": action, **values})

    def restore(self) -> None:
        if not self._changed:
            return
        if self._original_brightness is not None:
            self._set(self._p["brightness"], self._original_brightness)
        self._set(self._p["auto_exposure"], 0.75)  # automatic again on DirectShow/MSMF
        self._changed = False
