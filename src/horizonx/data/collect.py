"""`horizonx collect`: guided recording of labeled gestures in front of a real camera.

The participant follows on-screen instructions. Only hand landmarks are saved,
never images, so recordings can be shared within the team without exposing faces.
"""

from __future__ import annotations

import logging
import platform
import re
import textwrap
import threading
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

from horizonx import __version__
from horizonx.config import Config
from horizonx.core.landmarks import HAND_CONNECTIONS
from horizonx.core.types import TrackingResult
from horizonx.data.scripts import SCRIPTS, Phase, build_schedule, phase_at, total_seconds
from horizonx.recording.jsonl import JsonlRecorder

log = logging.getLogger(__name__)

PARTICIPANT_ID = re.compile(r"^[A-Za-z0-9_-]{1,32}$")


def ascii_text(text: str) -> str:
    """OpenCV's built-in fonts only draw ASCII: strip accents from on-screen prompts."""
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")


def session_path(out_dir: str | Path, participant: str, now: datetime | None = None) -> Path:
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    return Path(out_dir) / f"{participant}-{stamp}.jsonl"


def run_collect(
    cfg: Config,
    *,
    participant: str,
    out_dir: str | Path = "recordings",
    script: str = "default",
    extra_meta: dict[str, Any] | None = None,
) -> tuple[Path, bool]:
    """Record one guided session. Returns (file, aborted)."""
    from horizonx.capture.sources import Camera, iter_results
    from horizonx.tracking import create_tracker

    if not PARTICIPANT_ID.match(participant):
        raise ValueError("Participant id: up to 32 letters, digits, '-' or '_' (an anonymous code, not a name)")
    if script not in SCRIPTS:
        raise ValueError(f"Unknown script '{script}' (known: {', '.join(SCRIPTS)})")
    steps = SCRIPTS[script]
    schedule = build_schedule(steps)
    meta = {
        "participant": participant,
        "script": script,
        "created": datetime.now().isoformat(timespec="seconds"),
        "engine": __version__,
        "platform": platform.system(),
        "camera": {"index": cfg.camera.index, "width": cfg.camera.width, "height": cfg.camera.height, "mirror": cfg.camera.mirror},
        **(extra_meta or {}),
        "steps": [step.to_dict() for step in steps],
    }
    path = session_path(out_dir, participant)
    camera = Camera(cfg.camera)
    tracker = create_tracker(cfg.tracking, running_mode="video")
    overlay = CollectOverlay(total_seconds(schedule))
    recorder = JsonlRecorder(path, meta=meta)
    stop = threading.Event()
    aborted = False
    t0: float | None = None
    try:
        camera.start()
        log.info("Recording %s (%.0f s). Follow the window; q aborts.", path.name, total_seconds(schedule))
        for frame, result in iter_results(camera, tracker, stop):
            t0 = result.t if t0 is None else t0
            phase = phase_at(schedule, result.t - t0)
            if phase is None:
                break
            recorder.write(result, label=None if phase.prep else phase.step.label, step=phase.index)
            if overlay.show(frame, result, phase, result.t - t0) == "quit":
                aborted = True
                break
    finally:
        stop.set()
        camera.stop()
        tracker.close()
        overlay.close()
        recorder.close()
    return path, aborted


class CollectOverlay:
    WINDOW = "HorizonX - collecte"

    def __init__(self, total: float) -> None:
        import cv2

        self.cv2 = cv2
        self.total = total

    def show(self, frame: np.ndarray, result: TrackingResult, phase: Phase, elapsed: float) -> str | None:
        cv2 = self.cv2
        img = frame.copy()
        h, w = img.shape[:2]
        font = cv2.FONT_HERSHEY_SIMPLEX
        for hand in result.hands:
            pts = [(int(x * w), int(y * h)) for x, y, _ in hand.landmarks]
            for a, b in HAND_CONNECTIONS:
                cv2.line(img, pts[a], pts[b], (200, 200, 200), 2, cv2.LINE_AA)
            for p in pts:
                cv2.circle(img, p, 3, (255, 160, 60), -1, cv2.LINE_AA)
        remaining = max(0.0, phase.end - elapsed)
        if phase.prep:
            title, color = f"Preparez-vous ({remaining:.0f} s)", (0, 200, 255)
        else:
            title, color = f"Etape {phase.index + 1} : {remaining:.0f} s", (80, 220, 80)
        text = textwrap.wrap(ascii_text(phase.step.say), width=max(20, w // 11))
        banner = 34 + 24 * len(text)
        cv2.rectangle(img, (0, 0), (w, banner), (25, 25, 25), -1)
        cv2.putText(img, title, (12, 24), font, 0.65, color, 2, cv2.LINE_AA)
        for i, line in enumerate(text):
            cv2.putText(img, line, (12, 50 + 24 * i), font, 0.6, (240, 240, 240), 1, cv2.LINE_AA)
        if not result.hands and phase.step.label != "none":
            cv2.putText(img, "main non detectee", (12, h - 20), font, 0.6, (60, 60, 230), 2, cv2.LINE_AA)
        done = min(1.0, elapsed / self.total) if self.total else 1.0
        cv2.rectangle(img, (0, h - 8), (int(w * done), h), (80, 220, 80), -1)
        cv2.imshow(self.WINDOW, img)
        key = cv2.waitKey(1) & 0xFF
        return "quit" if key in (ord("q"), 27) else None

    def close(self) -> None:
        try:
            self.cv2.destroyWindow(self.WINDOW)
        except Exception:
            pass
