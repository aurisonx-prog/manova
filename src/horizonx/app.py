"""Composition root: wires camera, tracker, engine, outputs, server and UI together."""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from horizonx.config import Config
from horizonx.core.events import EventBus
from horizonx.core.types import TrackingResult
from horizonx.engine import Engine
from horizonx.outputs import LogSink, Router, create_sinks
from horizonx.outputs.screen import make_dpi_aware

log = logging.getLogger("horizonx")


def setup_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def start_hotkey(combo: str, engine: Engine) -> Any:
    """Global pause/resume shortcut: the safety net when the virtual mouse misbehaves."""
    if not combo:
        return None
    try:
        from pynput import keyboard

        listener = keyboard.GlobalHotKeys({combo: lambda: engine.submit({"type": "toggle_pause"})})
        listener.start()
        return listener
    except Exception as exc:
        log.warning("Global hotkey %s unavailable: %s", combo, exc)
        return None


def run_live(
    cfg: Config,
    *,
    dry_run: bool = False,
    record: str | None = None,
    source: str | None = None,
    config_path: str | Path | None = None,
    diagnostics: bool = True,
) -> int:
    from horizonx.capture.sources import Camera, VideoFile, iter_results
    from horizonx.tracking import create_tracker

    make_dpi_aware()  # before any window exists
    bus = EventBus()
    router = Router(create_sinks(cfg.outputs, dry_run=dry_run))
    recorder = None
    if record:
        from horizonx.recording.jsonl import JsonlRecorder

        recorder = JsonlRecorder(record)
    engine = Engine(cfg, router, bus, recorder, config_path=config_path)
    session = None
    if diagnostics and cfg.diagnostics.enabled:
        from horizonx.diagnostics.session import SessionDiagnostics

        details = {"dry_run": dry_run, "source": source or "camera", "outputs": router.names, "mode": cfg.mode}
        session = SessionDiagnostics(cfg, kind="run", details=details)
        session.attach(engine)
    server = hotkey = overlay = None
    stop = threading.Event()
    frames: Any = None
    tracker: Any = None
    try:
        tracker = create_tracker(cfg.tracking, running_mode="video")
        frames = VideoFile(source, mirror=cfg.camera.mirror, zoom=cfg.camera.zoom) if source else Camera(cfg.camera)
        router.start()
        if cfg.server.enabled:
            from horizonx.server.ws_server import WsServer

            server = WsServer(cfg.server, engine, bus)
            server.start()
            log.info("Viewer: %s (WebSocket endpoint /ws)", server.url)
        if "desktop" in router.names:
            hotkey = start_hotkey(cfg.outputs.desktop.hotkey, engine)
            if hotkey is not None:
                log.info("Pause/resume at any time with %s", cfg.outputs.desktop.hotkey)
        if cfg.debug_window:
            from horizonx.ui.debug_overlay import DebugOverlay

            overlay = DebugOverlay()
        frames.start()
        if session is not None:
            session.camera_info = dict(getattr(frames, "info", {}) or {"source": source})
            session.camera = frames
            session.details["tracker"] = getattr(tracker, "name", "?")
        log.info(
            "Mode '%s' -> outputs %s. Show an open palm for %.1f s to engage.",
            cfg.mode, ", ".join(router.names), cfg.engagement.hold_s,
        )
        engine.live_clock = source is None  # camera timestamps are time.monotonic()
        engine.run(iter_results(frames, tracker, stop, engine.note_tracking), overlay=overlay)
    except KeyboardInterrupt:
        log.info("Interrupted")
    except Exception:
        log.exception("The engine stopped on an error")
        raise
    finally:
        stop.set()
        if frames is not None:
            frames.stop()
        if tracker is not None:
            tracker.close()
        if overlay is not None:
            overlay.close()
        if hotkey is not None:
            hotkey.stop()
        if server is not None:
            server.stop()
        router.close()
        if recorder is not None:
            recorder.close()
            log.info("Recorded %d frames to %s", recorder.count, recorder.path)
        if session is not None:
            session.close(engine)
            print(f"Session logs: {session.dir}  (horizonx logs to read them)")
    return 0


def run_replay(cfg: Config, path: str | Path, *, speed: float = 0.0, use_outputs: bool = False) -> dict[str, Any]:
    """Replay a recording through the engine.

    Intents are only logged unless `use_outputs` is set, so a replay never
    moves the mouse by surprise.
    """
    from horizonx.recording.jsonl import read_jsonl

    log_sink = LogSink()
    extra = create_sinks(cfg.outputs) if use_outputs else []
    router = Router([log_sink, *[s for s in extra if s.name != "log"]])
    engine = Engine(cfg, router, EventBus())
    engagements = []
    engine.bus.subscribe(lambda topic, payload: engagements.append(payload) if topic == "engagement" else None)
    count = 0

    def results() -> Iterator[tuple[None, TrackingResult]]:
        nonlocal count
        for result in read_jsonl(path, speed=speed):
            count += 1
            yield None, result

    router.start()
    try:
        engine.run(results())
    finally:
        router.close()
    return {
        "frames": count,
        "commands": [c.value for c in log_sink.commands_seen()],
        "engagements": sum(1 for e in engagements if e.get("engaged")),
    }


def run_demo(
    cfg: Config, *, loop: bool = True, use_outputs: bool = False, config_path: str | Path | None = None
) -> int:
    """Stream a scripted synthetic session in real time over the WebSocket API.

    Lets the UI team build and demo the app without a camera. Intents are only
    logged unless outputs are explicitly requested.
    """
    import time

    from horizonx.simulation import DEMO_SCRIPT, timeline

    bus = EventBus()
    extra = create_sinks(cfg.outputs) if use_outputs else []
    router = Router([LogSink(), *[s for s in extra if s.name != "log"]])
    engine = Engine(cfg, router, bus, config_path=config_path)
    server = None
    results = timeline(DEMO_SCRIPT)
    period = results[-1].t + 1 / 30
    try:
        router.start()
        if cfg.server.enabled:
            from horizonx.server.ws_server import WsServer

            server = WsServer(cfg.server, engine, bus)
            server.start()
            log.info("Viewer: %s (WebSocket endpoint /ws)", server.url)
        log.info("Demo session in mode '%s' (%.0f s%s). Ctrl+C to stop.", cfg.mode, period, ", looping" if loop else "")
        start, offset = time.monotonic(), 0.0
        while True:
            for result in results:
                t = result.t + offset  # timestamps keep increasing across loops
                delay = start + t - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
                engine.step(TrackingResult(t, result.frame_size, result.hands))
                if engine.stop_requested:
                    return 0
            if not loop:
                return 0
            offset += period
    except KeyboardInterrupt:
        log.info("Interrupted")
        return 0
    finally:
        router.dispatch(engine.mode.release())
        if server is not None:
            server.stop()
        router.close()
