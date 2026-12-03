"""Runtime settings: partial updates, persistence, the WebSocket commands and onboarding hints."""

import json
import tomllib
from pathlib import Path

import pytest
from websockets.sync.client import connect

from horizonx.config import (
    Config,
    ConfigError,
    QualityConfig,
    apply_changes,
    bindings_overrides,
    changed_paths,
    dump_toml,
    is_live,
    load_config,
    resolve_config_path,
    save_config,
)
from horizonx.engine import Engine
from horizonx.gestures.quality import hand_hints
from horizonx.gestures.recognizer import HandState
from horizonx.outputs import LogSink, Router
from horizonx.server.ws_server import WsServer
from horizonx.simulation import timeline


def test_toml_writer_round_trips_the_whole_config():
    data = Config().to_dict()
    assert tomllib.loads(dump_toml(data)) == data


def test_saved_file_only_holds_what_changed(tmp_path):
    cfg = apply_changes(
        Config(),
        {"mode": "tv", "pointer": {"beta": 4.5}, "modes": {"tv": {"bindings": {"hold:fist": {"command": "home", "after": 0.7}}}}},
    )
    path = save_config(cfg, tmp_path / "settings" / "config.toml")
    text = path.read_text(encoding="utf-8")
    assert "beta = 4.5" in text and "[camera]" not in text
    assert load_config(path).to_dict() == cfg.to_dict()


def test_partial_updates_are_validated_on_a_copy():
    cfg = Config()
    with pytest.raises(ConfigError):
        apply_changes(cfg, {"pointer": {"zone": [0.9, 0.0, 0.1, 1.0]}})
    with pytest.raises(ConfigError, match="pointer.warp"):
        apply_changes(cfg, {"pointer": {"warp": 1}})
    assert cfg.pointer.zone == Config().pointer.zone


def test_changed_paths_and_live_settings():
    changes = {"pointer": {"beta": 4.0}, "camera": {"index": 1}, "modes": {"tv": {"bindings": {}}}}
    assert changed_paths(changes) == ["pointer.beta", "camera.index", "modes.tv.bindings"]
    assert is_live("pointer.beta") and is_live("modes.tv.bindings")
    assert not is_live("camera.index") and not is_live("server.port")


def test_binding_overrides_reproduce_a_full_table():
    table = Config().bindings_for("tv")
    table.pop("swipe:up")
    table["tap:rock"] = "mute"
    cfg = Config()
    cfg.modes["tv"].bindings = bindings_overrides("tv", table)
    assert cfg.bindings_for("tv") == table


def test_explicit_config_wins_over_the_user_file(tmp_path, monkeypatch):
    user_file = tmp_path / "user.toml"
    monkeypatch.setattr("horizonx.config.user_config_path", lambda: user_file)
    assert resolve_config_path(None) is None
    user_file.write_text('mode = "tv"\n', encoding="utf-8")
    assert resolve_config_path(None) == user_file
    assert resolve_config_path("other.toml") == Path("other.toml")


def make_engine(tmp_path):
    engine = Engine(Config(), Router([LogSink()]), config_path=tmp_path / "config.toml")
    events = []
    engine.bus.subscribe(lambda topic, payload: events.append((topic, payload)))
    return engine, events


def test_live_update_keeps_the_user_engaged(tmp_path):
    engine, events = make_engine(tmp_path)
    frames = timeline([("open_palm", 1.2)])
    for result in frames[:-1]:
        engine.step(result)
    assert engine.engagement.engaged
    engine.submit({"type": "update_config", "changes": {"pointer": {"zone": [0.3, 0.3, 0.7, 0.7]}, "camera": {"index": 2}}})
    engine.step(frames[-1])
    changed = [payload for topic, payload in events if topic == "config_changed"]
    assert changed == [{"applied": ["pointer.zone"], "restart_required": ["camera.index"]}]
    assert engine.modes["desktop"].pointer.zone == (0.3, 0.3, 0.7, 0.7)
    assert engine.engagement.engaged
    frame = [payload for topic, payload in events if topic == "frame"][-1]
    assert frame["hand"]["hints"] == []


def test_save_keeps_runtime_bindings_and_mode(tmp_path):
    engine, events = make_engine(tmp_path)
    table = engine.bindings_snapshot()["tv"]
    table["tap:rock"] = "mute"
    engine.submit({"type": "set_bindings", "mode": "tv", "bindings": table})
    engine.submit({"type": "set_mode", "mode": "presentation"})
    engine.submit({"type": "save_config"})
    engine.step(timeline([(None, 0.04)])[0])
    saved = [payload for topic, payload in events if topic == "config_saved"]
    assert saved == [{"path": str(tmp_path / "config.toml")}]
    reloaded = load_config(tmp_path / "config.toml")
    assert reloaded.mode == "presentation"
    assert reloaded.bindings_for("tv")["tap:rock"] == "mute"


def test_invalid_update_is_reported_not_raised(tmp_path):
    engine, events = make_engine(tmp_path)
    engine.submit({"type": "update_config", "changes": {"pointer": {"beta": "fast"}}})
    engine.step(timeline([(None, 0.04)])[0])
    assert any(topic == "error" and "pointer.beta" in payload["message"] for topic, payload in events)


def receive(ws, kind, limit=100):
    for _ in range(limit):
        msg = json.loads(ws.recv(timeout=5))
        if msg["type"] == kind:
            return msg
    raise AssertionError(f"no '{kind}' message received")


def test_update_config_over_websocket(tmp_path):
    cfg = Config()
    cfg.server.port = 0
    engine = Engine(cfg, Router([LogSink()]), config_path=tmp_path / "config.toml")
    server = WsServer(cfg.server, engine, engine.bus)
    server.start()
    try:
        with connect(f"ws://127.0.0.1:{server.port}/ws") as ws:
            receive(ws, "hello")
            ws.send(json.dumps({"id": 1, "type": "update_config", "changes": {"engagement": {"hold_s": 0.9}}}))
            assert receive(ws, "ack")["id"] == 1
            ws.send(json.dumps({"id": 2, "type": "update_config", "changes": {"engagement": {"hold_s": "long"}}}))
            error = receive(ws, "error")
            assert error["id"] == 2 and "engagement.hold_s" in error["message"]
            engine.step(timeline([(None, 0.04)])[0])
            assert receive(ws, "config_changed")["applied"] == ["engagement.hold_s"]
            assert engine.cfg.engagement.hold_s == 0.9
    finally:
        server.stop()


def test_onboarding_hints():
    quality = QualityConfig()
    assert hand_hints(HandState(hand_size=0.05, raw_position=(0.5, 0.5)), 0.95, quality) == ["too_far"]
    assert hand_hints(HandState(hand_size=0.25, raw_position=(0.02, 0.5)), 0.95, quality) == ["near_edge"]
    assert hand_hints(HandState(hand_size=0.7, raw_position=(0.5, 0.5)), 0.5, quality) == ["too_close", "low_confidence"]
    assert hand_hints(HandState(hand_size=0.25, raw_position=(0.5, 0.5)), 0.95, quality) == []
