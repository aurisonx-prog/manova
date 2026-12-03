"""Cursor glide between camera frames, camera exposure settings and latency measurement."""

from __future__ import annotations

import threading
import time

import numpy as np
import pytest

from horizonx.capture.exposure import FpsGuard, exposure_for_fps
from horizonx.capture.sources import apply_exposure, iter_results
from horizonx.config import CameraConfig, Config, ConfigError, apply_changes
from horizonx.core.events import EventBus
from horizonx.core.types import TrackingResult
from horizonx.engine import Engine
from horizonx.outputs import LogSink, Router
from horizonx.outputs.pointer_glide import PointerGlide


class Clock:
    def __init__(self) -> None:
        self.t = 100.0

    def __call__(self) -> float:
        return self.t


def make_glide() -> tuple[PointerGlide, Clock, list[tuple[float, float]]]:
    clock, moves = Clock(), []
    return PointerGlide(lambda x, y: moves.append((x, y)), hz=120, clock=clock), clock, moves


def test_glide_slides_between_targets_over_one_frame() -> None:
    glide, clock, moves = make_glide()
    glide.set_target(0.0, 0.0)
    glide.tick()
    assert moves == [(0.0, 0.0)]
    clock.t += 1 / 30
    glide.set_target(0.3, 0.0)
    clock.t += 1 / 60  # half a frame later: about half way
    glide.tick()
    assert 0.1 < moves[-1][0] < 0.2
    clock.t += 1 / 30  # a frame later: on the target, and it stays there
    glide.tick()
    assert moves[-1] == pytest.approx((0.3, 0.0))
    count = len(moves)
    clock.t += 0.01
    glide.tick()
    assert len(moves) == count  # no redundant moves once arrived


def test_glide_flush_jumps_to_the_target_before_a_click() -> None:
    glide, clock, moves = make_glide()
    glide.set_target(0.0, 0.0)
    clock.t += 1 / 30
    glide.set_target(0.5, 0.5)
    glide.flush()
    assert moves[-1] == (0.5, 0.5)


def test_glide_jumps_after_a_long_gap() -> None:
    glide, clock, moves = make_glide()
    glide.set_target(0.0, 0.0)
    clock.t += 1.0  # hand lost for a second: no slow slide from the old position
    glide.set_target(0.8, 0.2)
    glide.tick()
    assert moves[-1] == (0.8, 0.2)


def test_glide_thread_moves_the_cursor() -> None:
    moves: list[tuple[float, float]] = []
    glide = PointerGlide(lambda x, y: moves.append((x, y)), hz=200)
    glide.start()
    try:
        glide.set_target(0.4, 0.6)
        deadline = time.monotonic() + 1.0
        while not moves and time.monotonic() < deadline:
            time.sleep(0.005)
    finally:
        glide.stop()
    assert moves and moves[-1] == (0.4, 0.6)


def test_pointer_hz_is_validated() -> None:
    cfg = Config()
    assert apply_changes(cfg, {"outputs": {"desktop": {"pointer_hz": 0}}}).outputs.desktop.pointer_hz == 0
    with pytest.raises(ConfigError):
        apply_changes(cfg, {"outputs": {"desktop": {"pointer_hz": 5}}})


class FakeCapture:
    def __init__(self, accept: bool = True) -> None:
        self.accept = accept
        self.calls: list[tuple[int, float]] = []

    def set(self, prop: int, value: float) -> bool:
        self.calls.append((prop, value))
        return self.accept


def test_exposure_left_to_the_driver_by_default() -> None:
    cap = FakeCapture()
    apply_exposure(cap, CameraConfig())
    assert cap.calls == []


def test_fixed_exposure_and_gain() -> None:
    import cv2

    cap = FakeCapture()
    apply_exposure(cap, CameraConfig(auto_exposure=False, exposure=-7.0, gain=40.0))
    assert (cv2.CAP_PROP_AUTO_EXPOSURE, 0.25) in cap.calls
    assert (cv2.CAP_PROP_EXPOSURE, -7.0) in cap.calls
    assert (cv2.CAP_PROP_GAIN, 40.0) in cap.calls


def test_refused_exposure_only_warns(caplog: pytest.LogCaptureFixture) -> None:
    apply_exposure(FakeCapture(accept=False), CameraConfig(auto_exposure=False))
    assert "refused exposure" in caplog.text


def test_latency_is_measured_on_a_live_clock() -> None:
    engine = Engine(Config(), Router([LogSink()]), EventBus())
    engine.step(TrackingResult(time.monotonic(), (640, 480), ()))
    assert "latency_ms" not in engine.status()  # recordings and demos have no live clock
    engine.live_clock = True
    engine.step(TrackingResult(time.monotonic() - 0.05, (640, 480), ()))
    engine.note_tracking(0.02)
    status = engine.status()
    assert status["latency_ms"] >= 50 and status["tracking_ms"] == pytest.approx(20, abs=0.1)


def test_iter_results_reports_tracking_time() -> None:
    class Source:
        finished = False

        def __init__(self) -> None:
            self.left = 2

        def read(self, timeout: float = 1.0) -> tuple[object, float] | None:
            if not self.left:
                self.finished = True
                return None
            self.left -= 1
            return object(), 1.0

    class Tracker:
        def process(self, frame: object, t: float) -> TrackingResult:
            return TrackingResult(t, (640, 480), ())

    timings: list[float] = []
    results = list(iter_results(Source(), Tracker(), threading.Event(), timings.append))
    assert len(results) == 2 and len(timings) == 2 and all(t >= 0 for t in timings)


class FakeDriver:
    """Camera properties: auto exposure gives 8 fps, a fixed exposure 30 fps and a darker image."""

    def __init__(self, refuse_exposure: bool = False) -> None:
        self.values = {"auto_exposure": 0.75, "exposure": -3.0, "brightness": 0.0}
        self.refuse_exposure = refuse_exposure

    def set(self, prop: str, value: float) -> bool:
        if prop == "exposure" and self.refuse_exposure:
            return False
        self.values[prop] = value
        return True

    def get(self, prop: str) -> float:
        return self.values[prop]

    def frame(self) -> np.ndarray:
        level = 130 if self.values["auto_exposure"] == 0.75 else 50 + 1.4 * self.values["brightness"]
        return np.full((48, 64, 3), level, np.uint8)


def drive(guard: FpsGuard, driver: FakeDriver, seconds: float) -> None:
    t = 0.0
    while t < seconds:
        fps = 8.0 if driver.values["auto_exposure"] == 0.75 else 30.0
        guard.feed(t, driver.frame())
        t += 1.0 / fps


def make_guard(driver: FakeDriver) -> FpsGuard:
    props = {"auto_exposure": "auto_exposure", "exposure": "exposure", "brightness": "brightness"}
    return FpsGuard(driver.set, driver.get, 30, 90, props=props)  # type: ignore[arg-type]


def test_fps_guard_fixes_exposure_then_brightens() -> None:
    driver = FakeDriver()
    guard = make_guard(driver)
    drive(guard, driver, 10)
    assert guard.state == "done"
    assert driver.values["exposure"] == -5.0 and driver.values["auto_exposure"] == 0.25
    assert driver.values["brightness"] == 32.0  # 50 + 1.4 * 32 = 94.8 >= 90
    assert [a["action"] for a in guard.adjustments] == ["fixed_exposure", "brightness", "brightness", "settled"]
    guard.restore()
    assert driver.values["auto_exposure"] == 0.75 and driver.values["brightness"] == 0.0


def test_fps_guard_leaves_a_fast_camera_alone() -> None:
    driver = FakeDriver()
    guard = make_guard(driver)
    for i in range(120):
        guard.feed(i / 30, driver.frame())
    assert guard.state == "done" and guard.adjustments == []
    guard.restore()
    assert driver.values["auto_exposure"] == 0.75


def test_fps_guard_gives_up_when_the_driver_refuses() -> None:
    driver = FakeDriver(refuse_exposure=True)
    guard = make_guard(driver)
    drive(guard, driver, 5)
    assert guard.state == "done" and guard.adjustments == []


def test_exposure_for_fps() -> None:
    assert exposure_for_fps(30) == -5.0 and exposure_for_fps(15) == -4.0 and exposure_for_fps(60) == -6.0


def test_calibrated_zone_is_never_tiny() -> None:
    from horizonx.interaction.pointer import zone_from_samples

    points = [(0.5 + 0.01 * (i % 5), 0.5 + 0.01 * (i % 3)) for i in range(50)]
    x0, y0, x1, y1 = zone_from_samples(points)
    assert x1 - x0 >= 0.29 and y1 - y0 >= 0.29
