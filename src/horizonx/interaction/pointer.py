"""Hand to screen mapping: active zone, One Euro smoothing, calibration."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

from horizonx.config import ConfigError, PointerConfig
from horizonx.interaction.one_euro import OneEuroFilter


def _clamp01(v: float) -> float:
    return 0.0 if v < 0.0 else 1.0 if v > 1.0 else v


class PointerMapper:
    """Maps the palm position inside an "active zone" of the image to the whole screen.

    A zone smaller than the image lets small arm movements cover the screen
    and keeps the hand away from the image borders, where tracking drops.
    """

    def __init__(self, cfg: PointerConfig) -> None:
        self.cfg = cfg
        self._fx = OneEuroFilter(cfg.min_cutoff, cfg.beta, cfg.d_cutoff)
        self._fy = OneEuroFilter(cfg.min_cutoff, cfg.beta, cfg.d_cutoff)
        self.set_zone(cfg.zone)

    def set_zone(self, zone: Sequence[float]) -> None:
        x0, y0, x1, y1 = (float(v) for v in zone)
        if not (0.0 <= x0 < x1 <= 1.0 and 0.0 <= y0 < y1 <= 1.0):
            raise ConfigError(f"Invalid pointer zone {list(zone)}")
        self.zone = (x0, y0, x1, y1)

    def reset(self) -> None:
        self._fx.reset()
        self._fy.reset()

    def map(self, t: float, x: float, y: float) -> tuple[float, float]:
        x0, y0, x1, y1 = self.zone
        u = self._fx(t, (x - x0) / (x1 - x0))
        v = self._fy(t, (y - y0) / (y1 - y0))
        return _clamp01(u), _clamp01(v)


def zone_from_samples(
    points: Sequence[tuple[float, float]], margin: float = 0.03, min_size: float = 0.3, comfort: float = 0.75
) -> tuple[float, float, float, float]:
    """Comfortable zone from palm positions collected during calibration (outliers trimmed).

    The zone keeps the central `comfort` share of the sweep: people sweep to their limit
    when calibrating, and reaching that limit for every screen edge tires the arm.
    """
    if len(points) < 10:
        raise ValueError("Not enough samples: move your hand around the comfortable area for a few seconds")
    arr = np.asarray(points, dtype=float)
    x_lo, x_hi = np.percentile(arr[:, 0], [3, 97])
    y_lo, y_hi = np.percentile(arr[:, 1], [3, 97])

    def widen(lo: float, hi: float) -> tuple[float, float]:
        center, half = (lo + hi) / 2, (hi - lo) / 2 * comfort
        lo, hi = center - half - margin, center + half + margin
        if hi - lo < min_size:
            center = (lo + hi) / 2
            lo, hi = center - min_size / 2, center + min_size / 2
        return max(0.0, lo), min(1.0, hi)

    x0, x1 = widen(float(x_lo), float(x_hi))
    y0, y1 = widen(float(y_lo), float(y_hi))
    return (round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4))
