"""Frame sources: a low-latency threaded camera and a reproducible video file reader."""

from __future__ import annotations

import logging
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from horizonx.capture.exposure import FpsGuard
from horizonx.config import CameraConfig
from horizonx.core.types import TrackingResult

log = logging.getLogger(__name__)


class CaptureError(RuntimeError):
    """The camera or video cannot be opened or stopped delivering frames."""


class FrameSource(Protocol):
    finished: bool

    def start(self) -> None: ...

    def read(self, timeout: float = 1.0) -> tuple[np.ndarray, float] | None: ...

    def stop(self) -> None: ...


def prepare_frame(frame: np.ndarray, mirror: bool, zoom: float) -> np.ndarray:
    """Digital zoom (center crop) then selfie mirror."""
    if zoom > 1.0:
        h, w = frame.shape[:2]
        cw, ch = int(w / zoom), int(h / zoom)
        x0, y0 = (w - cw) // 2, (h - ch) // 2
        frame = frame[y0 : y0 + ch, x0 : x0 + cw]
    if mirror:
        import cv2

        frame = cv2.flip(frame, 1)
    return frame


def _api_preference(backend: str) -> int:
    import cv2

    if backend == "auto":
        if sys.platform == "win32":
            return cv2.CAP_DSHOW  # opens much faster than MSMF on most webcams
        if sys.platform == "darwin":
            return cv2.CAP_AVFOUNDATION
        return cv2.CAP_V4L2 if sys.platform.startswith("linux") else cv2.CAP_ANY
    names = {"dshow": "CAP_DSHOW", "msmf": "CAP_MSMF", "v4l2": "CAP_V4L2", "avfoundation": "CAP_AVFOUNDATION", "any": "CAP_ANY"}
    if backend not in names:
        raise CaptureError(f"Unknown camera backend '{backend}' (known: auto, {', '.join(names)})")
    return int(getattr(cv2, names[backend]))


def apply_exposure(cap: Any, cfg: CameraConfig) -> None:
    """Fixed exposure and gain, when asked. Drivers disagree on the values: check the log."""
    import cv2

    if not cfg.auto_exposure:
        # 0.25 = manual on DirectShow, MSMF and older V4L2 builds; 1 = manual on newer V4L2 builds
        if not cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 0.25):
            cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 1)
        if not cap.set(cv2.CAP_PROP_EXPOSURE, cfg.exposure):
            log.warning("This camera driver refused exposure %g (try another value or camera.backend)", cfg.exposure)
    if cfg.gain >= 0 and not cap.set(cv2.CAP_PROP_GAIN, cfg.gain):
        log.warning("This camera driver refused gain %g", cfg.gain)
    if cfg.brightness >= 0 and not cap.set(cv2.CAP_PROP_BRIGHTNESS, cfg.brightness):
        log.warning("This camera driver refused brightness %g", cfg.brightness)


class Camera:
    """Grabs frames on a background thread and always serves the newest one.

    A consumer slower than the camera then never accumulates latency, which
    is what happens when reading OpenCV's internal buffer directly.
    """

    def __init__(self, cfg: CameraConfig) -> None:
        self.cfg = cfg
        self.finished = False
        self._cap: Any = None
        self._thread: threading.Thread | None = None
        self._running = False
        self._cond = threading.Condition()
        self._frame: np.ndarray | None = None
        self._t = 0.0
        self._seq = 0
        self._served = 0
        self._error: Exception | None = None
        self.info: dict[str, Any] = {}  # what the driver actually granted, for the session logs
        self.delivered_fps = 0.0
        self.guard: FpsGuard | None = None

    def start(self) -> None:
        import cv2

        cap = cv2.VideoCapture(self.cfg.index, _api_preference(self.cfg.backend))
        if not cap.isOpened():
            raise CaptureError(f"Cannot open camera #{self.cfg.index} (missing, or used by another app?)")
        if self.cfg.fourcc:
            cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*self.cfg.fourcc))
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.cfg.width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.cfg.height)
        cap.set(cv2.CAP_PROP_FPS, self.cfg.fps)
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        apply_exposure(cap, self.cfg)
        self.info = {
            "index": self.cfg.index,
            "backend": cap.getBackendName() if hasattr(cap, "getBackendName") else self.cfg.backend,
            "width": int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
            "height": int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)),
            "fps_reported": cap.get(cv2.CAP_PROP_FPS),
            "auto_exposure": self.cfg.auto_exposure,
            "exposure": cap.get(cv2.CAP_PROP_EXPOSURE),
            "gain": cap.get(cv2.CAP_PROP_GAIN),
            "brightness": cap.get(cv2.CAP_PROP_BRIGHTNESS),
        }
        if self.cfg.fps_guard and self.cfg.auto_exposure:
            self.guard = FpsGuard(cap.set, cap.get, self.cfg.fps, self.cfg.target_brightness)
        log.info(
            "Camera #%d opened: %dx%d @ %.0f fps, exposure %s, gain %s",
            self.cfg.index,
            int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
            int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)),
            cap.get(cv2.CAP_PROP_FPS),
            "auto" if self.cfg.auto_exposure else f"{cap.get(cv2.CAP_PROP_EXPOSURE):g}",
            f"{cap.get(cv2.CAP_PROP_GAIN):g}",
        )
        self._cap = cap
        self._running = True
        self._thread = threading.Thread(target=self._loop, name="camera", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        failures = 0
        window_start, window_frames, warned = time.monotonic(), 0, False
        while self._running:
            ok, frame = self._cap.read()
            if not ok or frame is None:
                failures += 1
                if failures > 100:
                    with self._cond:
                        self._error = CaptureError("The camera stopped delivering frames")
                        self._cond.notify_all()
                    return
                time.sleep(0.01)
                continue
            failures = 0
            t = time.monotonic()
            window_frames += 1
            if self.guard is not None and self.guard.state != "done":
                self.guard.feed(t, frame)
                window_start, window_frames = t, 0  # judge the frame rate once the guard is done
            if not warned and t - window_start >= 3.0:
                fps = self.delivered_fps = window_frames / (t - window_start)
                if fps < 0.7 * self.cfg.fps:
                    warned = True
                    log.warning(
                        "The camera delivers %.0f fps instead of %d: every movement lags. Usually auto exposure "
                        "in low light: add light, or set camera.auto_exposure = false (camera.exposure, camera.brightness)",
                        fps, self.cfg.fps,
                    )
                window_start, window_frames = t, 0
            frame = prepare_frame(frame, self.cfg.mirror, self.cfg.zoom)
            with self._cond:
                self._frame, self._t = frame, t
                self._seq += 1
                self._cond.notify_all()

    def read(self, timeout: float = 1.0) -> tuple[np.ndarray, float] | None:
        with self._cond:
            self._cond.wait_for(
                lambda: self._seq != self._served or self._error is not None or not self._running, timeout
            )
            if self._error is not None:
                raise self._error
            if self._seq == self._served or self._frame is None:
                return None
            self._served = self._seq
            return self._frame, self._t

    def stop(self) -> None:
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=2)
        if self._cap is not None:
            if self.guard is not None:
                self.guard.restore()  # driver settings outlive the process
            self._cap.release()
            self._cap = None
        with self._cond:
            self._cond.notify_all()


class VideoFile:
    """Reads a video file; timestamps come from the file so runs are reproducible."""

    def __init__(self, path: str | Path, mirror: bool = False, zoom: float = 1.0, realtime: bool = True) -> None:
        self.path = Path(path)
        self.mirror = mirror
        self.zoom = zoom
        self.realtime = realtime
        self.finished = False
        self._cap: Any = None
        self._fps = 30.0
        self._index = 0
        self._t0 = 0.0

    def start(self) -> None:
        import cv2

        self._cap = cv2.VideoCapture(str(self.path))
        if not self._cap.isOpened():
            raise CaptureError(f"Cannot open video file {self.path}")
        self._fps = self._cap.get(cv2.CAP_PROP_FPS) or 30.0
        self._t0 = time.monotonic()

    def read(self, timeout: float = 1.0) -> tuple[np.ndarray, float] | None:
        ok, frame = self._cap.read()
        if not ok:
            self.finished = True
            return None
        t = self._index / self._fps
        self._index += 1
        if self.realtime:
            delay = self._t0 + t - time.monotonic()
            if delay > 0:
                time.sleep(delay)
        return prepare_frame(frame, self.mirror, self.zoom), t

    def stop(self) -> None:
        if self._cap is not None:
            self._cap.release()
            self._cap = None


def iter_results(
    source: FrameSource,
    tracker: Any,
    stop: threading.Event,
    on_tracking: Callable[[float], None] | None = None,
) -> Iterator[tuple[np.ndarray, TrackingResult]]:
    """Yield (frame, tracking result) until `stop` is set or the source is exhausted.

    `on_tracking` receives the time spent in the tracker for each frame, in seconds.
    """
    while not stop.is_set():
        item = source.read(timeout=1.0)
        if item is None:
            if source.finished:
                return
            continue
        frame, t = item
        started = time.perf_counter()
        result = tracker.process(frame, t)
        if on_tracking is not None:
            on_tracking(time.perf_counter() - started)
        yield frame, result
