import json
from pathlib import Path

import pytest

from horizonx.config import Config, ConfigError, load_config, validate
from horizonx.core.types import Command, Intent
from horizonx.outputs import LogSink, Router, Sink
from horizonx.outputs.adb import ADB_KEYCODES, keyevent_line
from horizonx.outputs.desktop import build_keymap
from horizonx.outputs.roku import ROKU_KEYS, keypress_url
from horizonx.outputs.samsung import SamsungSink, key_message
from horizonx.config import SamsungOutputConfig

ROOT = Path(__file__).resolve().parents[1]
NAVIGATION = (Command.UP, Command.DOWN, Command.LEFT, Command.RIGHT, Command.SELECT, Command.BACK, Command.HOME)


def write(tmp_path, text):
    path = tmp_path / "cfg.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_example_config_matches_the_defaults():
    assert load_config(ROOT / "config" / "horizonx.example.toml").to_dict() == Config().to_dict()


def test_unknown_key_is_reported_with_its_path(tmp_path):
    with pytest.raises(ConfigError, match="camera.indx"):
        load_config(write(tmp_path, "[camera]\nindx = 1\n"))


def test_wrong_type_is_reported(tmp_path):
    with pytest.raises(ConfigError, match="camera.width"):
        load_config(write(tmp_path, "[camera]\nwidth = 'big'\n"))


def test_bindings_can_be_overridden_and_disabled(tmp_path):
    cfg = load_config(write(tmp_path, '[modes.tv.bindings]\n"hold:fist" = "home"\n"swipe:up" = "none"\n'))
    bindings = cfg.bindings_for("tv")
    assert bindings["hold:fist"] == "home"
    assert "swipe:up" not in bindings and "swipe:down" in bindings


def test_invalid_zone_is_rejected():
    cfg = Config()
    cfg.pointer.zone = [0.8, 0.1, 0.2, 0.9]
    with pytest.raises(ConfigError):
        validate(cfg)


def test_adb_keys_are_batched_in_one_shell_command():
    assert keyevent_line([19, 19, 23]) == "input keyevent 19 19 23\n"
    assert all(c in ADB_KEYCODES for c in NAVIGATION)


def test_roku_keypress_url():
    assert keypress_url("http://10.0.0.5:8060", Command.SELECT) == "http://10.0.0.5:8060/keypress/Select"
    assert all(c in ROKU_KEYS for c in NAVIGATION)


def test_samsung_message_url_and_play_pause_toggle():
    msg = json.loads(key_message("KEY_UP"))
    assert msg["method"] == "ms.remote.control" and msg["params"]["DataOfCmd"] == "KEY_UP"
    sink = SamsungSink(SamsungOutputConfig(host="10.0.0.9"))  # does not connect before start()
    assert sink.url().startswith("wss://10.0.0.9:8002/api/v2/channels/samsung.remote.control?name=")
    assert [sink.key_for(Command.PLAY_PAUSE) for _ in range(3)] == ["KEY_PLAY", "KEY_PAUSE", "KEY_PLAY"]


def test_router_only_sends_what_each_sink_supports():
    class TvLike(Sink):
        name = "tv"
        commands = frozenset({Command.UP})

        def __init__(self):
            self.got = []

        def handle(self, intent):
            self.got.append(intent)

    log, tv = LogSink(), TvLike()
    Router([log, tv]).dispatch([Intent.move(0.5, 0.5), Intent.cmd(Command.UP), Intent.cmd(Command.CLICK)])
    assert [i.command for i in tv.got] == [Command.UP]
    assert len(log.history) == 3


def test_desktop_keymap_overrides():
    keyboard = pytest.importorskip("pynput.keyboard")
    keymap = build_keymap({"back": "backspace", "home": "h"}, keyboard)
    assert keymap[Command.BACK] == keyboard.Key.backspace
    assert keymap[Command.HOME] == keyboard.KeyCode.from_char("h")
    with pytest.raises(ConfigError):
        build_keymap({"back": "not_a_key"}, keyboard)
    with pytest.raises(ConfigError):
        build_keymap({"warp": "a"}, keyboard)
