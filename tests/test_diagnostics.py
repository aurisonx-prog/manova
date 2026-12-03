"""Session logs: files written, statistics, automatic diagnosis and the `horizonx logs` command."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import numpy as np
import pytest

from horizonx.cli import main
from horizonx.config import Config
from horizonx.core.events import EventBus
from horizonx.core.types import TrackingResult
from horizonx.diagnostics.session import SessionDiagnostics, diagnose, format_summary, frame_brightness, list_sessions
from horizonx.engine import Engine
from horizonx.outputs import LogSink, Router
from horizonx.recording.jsonl import read_jsonl
from horizonx.simulation import DEMO_SCRIPT, timeline


def run_session(tmp_path: Path, brightness: int = 120, keep: int = 20) -> tuple[SessionDiagnostics, Engine]:
    cfg = Config()
    cfg.diagnostics.dir = str(tmp_path)
    cfg.diagnostics.keep_sessions = keep
    engine = Engine(cfg, Router([LogSink()]), EventBus())
    session = SessionDiagnostics(cfg, details={"test": True})
    session.attach(engine)
    frame = np.full((48, 64, 3), brightness, dtype=np.uint8)
    try:
        for result in timeline(DEMO_SCRIPT):
            engine.step(result, frame)
        logging.getLogger("horizonx.test").warning("a warning for the summary")
    finally:
        session.close(engine)
    return session, engine


def test_session_writes_all_files(tmp_path: Path) -> None:
    session, engine = run_session(tmp_path)
    names = {p.name for p in session.dir.iterdir()}
    assert names == {"engine.log", "events.jsonl", "landmarks.jsonl", "summary.json"}
    assert engine.diagnostics is None
    assert "a warning for the summary" in (session.dir / "engine.log").read_text(encoding="utf-8")
    events = [json.loads(line) for line in (session.dir / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    topics = {e["topic"] for e in events}
    assert {"gesture", "engagement", "metrics"} <= topics
    replayed = list(read_jsonl(session.dir / "landmarks.jsonl"))
    assert len(replayed) == session.frames


def test_summary_statistics(tmp_path: Path) -> None:
    session, _ = run_session(tmp_path)
    summary = json.loads((session.dir / "summary.json").read_text(encoding="utf-8"))
    st = summary["stats"]
    assert summary["finished"] is True and summary["details"] == {"test": True}
    assert st["frames"] == session.frames and st["engagements"] >= 1
    assert st["fps_median"] == pytest.approx(30, abs=1)
    assert st["brightness_median"] == pytest.approx(120, abs=1)
    assert st["latency_ms_median"] is None  # simulated timestamps: no live clock
    assert summary["problems"]["warnings"] >= 1
    assert summary["environment"]["horizonx"]
    assert "Diagnostic" in format_summary(summary)


def test_dark_session_is_diagnosed(tmp_path: Path) -> None:
    session, _ = run_session(tmp_path, brightness=25)
    codes = [f["code"] for f in session.summary()["diagnosis"]]
    assert codes[0] == "dark"


def test_low_fps_and_latency_diagnosis() -> None:
    cfg = Config()
    stats = {
        "frames": 900, "fps_median": 14.0, "fps_p5": 10.0, "brightness_median": 90.0,
        "latency_ms_p95": 140.0, "latency_ms_median": 90.0, "tracking_ms_median": 22.0,
        "engaged_ratio": 0.8, "hand_missing_while_engaged_ratio": 0.1, "hand_losses_while_engaged": 1,
        "duration_s": 60.0, "hand_visible_ratio": 0.9, "engagements": 1, "hints_ratio": {},
        "raw_unknown_ratio": 0.05, "raw_pose_changes_per_s": 1.0,
    }
    codes = [f["code"] for f in diagnose({"stats": stats, "problems": {"errors": 0}}, cfg)]
    assert codes[0] == "low_fps" and "latency" in codes


def test_old_sessions_are_pruned(tmp_path: Path) -> None:
    for i in range(3):
        (tmp_path / f"session-20000101-00000{i}").mkdir()
    run_session(tmp_path, keep=2)
    assert len(list_sessions(tmp_path)) == 2


def test_brightness_of_a_frame() -> None:
    assert frame_brightness(np.zeros((480, 640, 3), np.uint8)) == 0
    assert frame_brightness(np.full((480, 640, 3), 200, np.uint8)) == pytest.approx(200, abs=0.5)


def test_logs_command(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    run_session(tmp_path)
    config = tmp_path / "cfg.toml"
    config.write_text(f'[diagnostics]\ndir = {json.dumps(str(tmp_path))}\n', encoding="utf-8")
    assert main(["logs", "-c", str(config)]) == 0
    assert "Diagnostic" in capsys.readouterr().out
    assert main(["logs", "--list", "-c", str(config)]) == 0
    assert "session-" in capsys.readouterr().out
    assert main(["logs", "--json", "-c", str(config)]) == 0
    assert json.loads(capsys.readouterr().out)["stats"]["frames"] > 0


def test_live_engine_records_latency(tmp_path: Path) -> None:
    import time

    cfg = Config()
    cfg.diagnostics.dir = str(tmp_path)
    engine = Engine(cfg, Router([LogSink()]), EventBus())
    engine.live_clock = True
    session = SessionDiagnostics(cfg)
    session.attach(engine)
    try:
        for _ in range(5):
            engine.note_tracking(0.02)
            engine.step(TrackingResult(time.monotonic() - 0.03, (640, 480), ()))
    finally:
        session.close(engine)
    st = session.summary()["stats"]
    assert st["latency_ms_median"] >= 30 and st["tracking_ms_median"] == pytest.approx(20, abs=0.1)


def test_tiny_zone_is_diagnosed(tmp_path: Path) -> None:
    session, engine = run_session(tmp_path)
    engine.cfg.pointer.zone = [0.41, 0.41, 0.56, 0.56]
    assert "tiny_zone" in [f["code"] for f in session.summary()["diagnosis"]]


def test_gesture_counts_use_event_names(tmp_path: Path) -> None:
    session, _ = run_session(tmp_path)
    assert not any(key.startswith("?") for key in session.gestures)
    assert any(key.startswith("pose_start:") for key in session.gestures)
