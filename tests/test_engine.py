"""End-to-end scenarios: synthetic hands -> engine -> intents, no camera needed."""

from horizonx.simulation import DEMO_SCRIPT, timeline

from horizonx.app import run_replay
from horizonx.config import Config
from horizonx.core.types import Command, IntentKind
from horizonx.engine import Engine
from horizonx.outputs import LogSink, Router
from horizonx.recording.jsonl import JsonlRecorder

TV_SCRIPT = [
    ("open_palm", 1.0, (0.75, 0.55)),  # engage
    ("open_palm", 0.2, (0.75, 0.55), (0.20, 0.55)),  # swipe left
    ("open_palm", 0.4, (0.20, 0.55)),
    ("pinch", 0.2, (0.20, 0.55)),  # quick pinch = OK
    ("open_palm", 0.3, (0.20, 0.55)),
    ("fist", 0.8, (0.20, 0.55)),  # hold fist = back
    ("open_palm", 0.3, (0.20, 0.55)),
]


def make_engine(mode):
    cfg = Config()
    cfg.mode = mode
    sink = LogSink()
    return Engine(cfg, Router([sink])), sink


def play(engine, results):
    for result in results:
        engine.step(result)


def test_tv_swipe_select_back():
    engine, sink = make_engine("tv")
    play(engine, timeline(TV_SCRIPT))
    assert sink.commands_seen() == [Command.LEFT, Command.SELECT, Command.BACK]


def test_nothing_happens_without_engagement():
    engine, sink = make_engine("tv")
    play(engine, timeline([("pinch", 0.2), ("open_palm", 0.3), ("fist", 0.8), ("open_palm", 0.5), (None, 0.5)]))
    assert not engine.engagement.engaged
    assert len(sink.history) == 0


def test_tv_point_and_move_is_a_joystick_with_auto_repeat():
    engine, sink = make_engine("tv")
    play(engine, timeline([
        ("open_palm", 1.0, (0.5, 0.55)),
        ("point", 0.3, (0.5, 0.55)),
        ("point", 0.3, (0.5, 0.55), (0.5, 0.25)),  # move up
        ("point", 1.2, (0.5, 0.25)),  # hold: auto-repeat
        ("open_palm", 0.3, (0.5, 0.25)),
    ]))
    commands = sink.commands_seen()
    assert set(commands) == {Command.UP}
    assert len(commands) >= 3


def test_desktop_pointer_click_without_jump_and_scroll():
    engine, sink = make_engine("desktop")
    play(engine, timeline([
        ("open_palm", 1.0, (0.3, 0.3)),
        ("open_palm", 1.0, (0.3, 0.3), (0.7, 0.6)),
        ("open_palm", 0.3, (0.7, 0.6)),
        ("pinch", 0.25, (0.7, 0.6)),
        ("open_palm", 0.4, (0.7, 0.6)),
        ("victory", 0.3, (0.7, 0.6)),
        ("victory", 0.6, (0.7, 0.6), (0.7, 0.3)),  # hand up = scroll up
        ("victory", 0.5, (0.7, 0.3)),
        ("open_palm", 0.3, (0.7, 0.3)),
    ]))
    history = list(sink.history)
    kinds = [i.kind for i in history]
    moves = [i for i in history if i.kind is IntentKind.POINTER_MOVE]
    assert moves and max(m.x for m in moves) > 0.75 and min(m.x for m in moves) < 0.25
    down, up = kinds.index(IntentKind.BUTTON_DOWN), kinds.index(IntentKind.BUTTON_UP)
    assert down < up
    assert IntentKind.POINTER_MOVE not in kinds[down + 1 : up]  # the click lands where the cursor was
    scrolls = [i for i in history if i.kind is IntentKind.SCROLL]
    assert scrolls and all(i.y > 0 and i.x == 0 for i in scrolls)


def test_runtime_commands_mode_pause_and_calibration():
    engine, _ = make_engine("desktop")
    frames = timeline([("open_palm", 2.0, (0.3, 0.3), (0.7, 0.7))])
    engine.submit({"type": "set_mode", "mode": "tv"})
    engine.submit({"type": "pause"})
    engine.step(frames[0])
    assert engine.mode.name == "tv" and engine.paused
    engine.submit({"type": "resume"})
    engine.submit({"type": "calibrate", "action": "start"})
    play(engine, frames[1:])
    engine.submit({"type": "calibrate", "action": "finish"})
    engine.step(frames[-1])
    x0, _, x1, _ = engine.cfg.pointer.zone
    assert 0.25 <= x0 <= 0.35 and 0.65 <= x1 <= 0.75
    assert engine.modes["desktop"].pointer.zone == tuple(engine.cfg.pointer.zone)


def test_invalid_runtime_command_is_reported_not_raised():
    engine, _ = make_engine("tv")
    errors = []
    engine.bus.subscribe(lambda topic, payload: errors.append(payload) if topic == "error" else None)
    engine.submit({"type": "set_mode", "mode": "nope"})
    engine.step(timeline([(None, 0.1)])[0])
    assert errors and "nope" in errors[0]["message"]


def test_record_then_replay_gives_the_same_commands(tmp_path):
    path = tmp_path / "session.jsonl"
    results = timeline(TV_SCRIPT)
    with JsonlRecorder(path) as recorder:
        for result in results:
            recorder.write(result)
    cfg = Config()
    cfg.mode = "tv"
    summary = run_replay(cfg, path)
    assert summary == {"frames": len(results), "commands": ["left", "select", "back"], "engagements": 1}


def test_demo_session_shows_every_tv_gesture():
    engine, sink = make_engine("tv")
    play(engine, timeline(DEMO_SCRIPT))
    commands = [c.value for c in sink.commands_seen()]
    deduplicated = [c for i, c in enumerate(commands) if i == 0 or c != commands[i - 1]]
    assert deduplicated == ["left", "right", "up", "select", "play_pause", "volume_up", "back"]
