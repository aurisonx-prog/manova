import random

import pytest

from horizonx.config import JoystickConfig, PointerConfig
from horizonx.core.types import Command
from horizonx.interaction.joystick import Joystick
from horizonx.interaction.one_euro import OneEuroFilter
from horizonx.interaction.pointer import PointerMapper, zone_from_samples


def test_one_euro_removes_jitter_when_still():
    rnd = random.Random(1)
    noisy = [0.5 + rnd.uniform(-0.01, 0.01) for _ in range(120)]
    flt = OneEuroFilter(min_cutoff=0.8, beta=3.0)
    out = [flt(i / 30, x) for i, x in enumerate(noisy)]
    assert max(out[30:]) - min(out[30:]) < 0.5 * (max(noisy) - min(noisy))


def test_one_euro_follows_fast_moves_with_little_lag():
    flt = OneEuroFilter(min_cutoff=0.8, beta=3.0)
    out = [flt(i / 30, i / 30) for i in range(30)]  # 1 screen per second
    assert abs(out[-1] - 29 / 30) < 0.1


def test_pointer_maps_the_active_zone_to_the_screen_and_clamps():
    mapper = PointerMapper(PointerConfig(zone=[0.2, 0.2, 0.8, 0.8]))
    assert mapper.map(0.0, 0.5, 0.5) == pytest.approx((0.5, 0.5))
    mapper.reset()
    assert mapper.map(0.0, 0.1, 0.95) == (0.0, 1.0)


def test_zone_from_samples_trims_outliers_and_adds_a_margin():
    rnd = random.Random(2)
    points = [(rnd.uniform(0.3, 0.7), rnd.uniform(0.25, 0.6)) for _ in range(300)] + [(0.0, 0.0)]
    x0, y0, x1, y1 = zone_from_samples(points, comfort=1.0)
    assert 0.24 < x0 < 0.32 and 0.68 < x1 < 0.76
    assert 0.19 < y0 < 0.27 and 0.58 < y1 < 0.66
    # by default only the central 75 % of the sweep is kept: less arm travel per screen edge
    x0, y0, x1, y1 = zone_from_samples(points)
    assert 0.31 < x0 < 0.35 and 0.65 < x1 < 0.69
    with pytest.raises(ValueError):
        zone_from_samples(points[:3])


def test_joystick_dead_zone_first_press_and_initial_delay():
    joystick = Joystick(JoystickConfig())
    assert joystick.update(0.0, 0.3, 0.0) is None  # inside the dead zone
    assert joystick.update(0.1, 1.0, 0.0) is Command.RIGHT  # immediate first press
    assert joystick.update(0.3, 1.0, 0.0) is None  # waiting for the initial delay
    assert joystick.update(0.56, 1.0, 0.0) is Command.RIGHT
    assert joystick.repeating
    assert joystick.update(0.6, 0.0, -1.0) is Command.UP  # direction change is immediate


def test_joystick_repeats_faster_when_the_hand_is_further():
    def presses(offset):
        joystick = Joystick(JoystickConfig())
        return sum(joystick.update(i / 100, offset, 0.0) is not None for i in range(300))

    assert presses(1.8) > presses(0.9) > 1
