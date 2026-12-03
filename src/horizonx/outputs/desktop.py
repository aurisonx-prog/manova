"""Desktop output: native mouse and keyboard events through pynput.

Windows (SendInput), macOS (Quartz, needs the Accessibility permission) and
Linux X11. Wayland sessions block synthetic input: see docs/FEASIBILITY.md.
"""

from __future__ import annotations

import logging
from typing import Any

from horizonx.config import ConfigError, DesktopOutputConfig
from horizonx.core.types import Command, Intent, IntentKind
from horizonx.outputs.base import OutputError, Sink
from horizonx.outputs.pointer_glide import PointerGlide
from horizonx.outputs.screen import make_dpi_aware, screen_bounds

log = logging.getLogger(__name__)

DEFAULT_KEYMAP: dict[Command, str] = {
    Command.UP: "up",
    Command.DOWN: "down",
    Command.LEFT: "left",
    Command.RIGHT: "right",
    Command.SELECT: "enter",
    Command.BACK: "esc",
    Command.HOME: "home",
    Command.MENU: "menu",
    Command.PLAY_PAUSE: "media_play_pause",
    Command.VOLUME_UP: "media_volume_up",
    Command.VOLUME_DOWN: "media_volume_down",
    Command.MUTE: "media_volume_mute",
    Command.NEXT_TRACK: "media_next",
    Command.PREVIOUS_TRACK: "media_previous",
}
MOUSE_COMMANDS = {Command.CLICK: ("left", 1), Command.RIGHT_CLICK: ("right", 1), Command.DOUBLE_CLICK: ("left", 2)}


def resolve_key(name: str, keyboard: Any) -> Any:
    """'enter' -> Key.enter, 'a' -> KeyCode for 'a'."""
    if len(name) == 1:
        return keyboard.KeyCode.from_char(name)
    key = getattr(keyboard.Key, name, None)
    if key is None:
        raise ConfigError(f"Unknown key '{name}': use a pynput Key name (enter, esc, media_play_pause...) or one character")
    return key


def build_keymap(overrides: dict[str, str], keyboard: Any) -> dict[Command, Any]:
    names: dict[Command, str] = dict(DEFAULT_KEYMAP)
    for command, key in overrides.items():
        try:
            names[Command(command)] = key
        except ValueError:
            raise ConfigError(f"Unknown command '{command}' in outputs.desktop.keymap") from None
    keymap: dict[Command, Any] = {}
    for command, key in names.items():
        try:
            keymap[command] = resolve_key(key, keyboard)
        except ConfigError:
            if command.value in overrides:
                raise
            log.debug("Key %s does not exist on this platform", key)  # e.g. 'menu' on macOS
    return keymap


class DesktopSink(Sink):
    name = "desktop"
    supports_pointer = True

    def __init__(self, cfg: DesktopOutputConfig) -> None:
        try:
            from pynput import keyboard, mouse
        except Exception as exc:  # ImportError, or no X display on Linux
            raise OutputError(f"pynput unavailable ({exc}); on Linux synthetic input needs an X11 session") from exc
        make_dpi_aware()
        self._mouse = mouse.Controller()
        self._keyboard = keyboard.Controller()
        self._buttons = {"left": mouse.Button.left, "right": mouse.Button.right, "middle": mouse.Button.middle}
        self._keymap = build_keymap(cfg.keymap, keyboard)
        self.commands = frozenset(self._keymap) | frozenset(MOUSE_COMMANDS)
        self.bounds = screen_bounds(cfg.screen)
        self._pressed: set[str] = set()
        self._pixel: tuple[int, int] | None = None
        self._glide = PointerGlide(self._move_to, cfg.pointer_hz) if cfg.pointer_hz > 0 else None
        log.info("Desktop output on the %s screen: left=%d top=%d %dx%d", cfg.screen, *self.bounds)

    def start(self) -> None:
        if self._glide is not None:
            self._glide.start()

    def _move_to(self, x: float, y: float) -> None:
        left, top, width, height = self.bounds
        pixel = (int(round(left + x * (width - 1))), int(round(top + y * (height - 1))))
        if pixel != self._pixel:  # the glide thread ticks faster than the cursor moves a pixel
            self._pixel = pixel
            self._mouse.position = pixel

    def handle(self, intent: Intent) -> None:
        kind = intent.kind
        if kind is IntentKind.POINTER_MOVE:
            if self._glide is not None:
                self._glide.set_target(intent.x, intent.y)
            else:
                self._move_to(intent.x, intent.y)
            return
        if self._glide is not None:
            self._glide.flush()  # buttons, scroll and keys act where the cursor was aimed
        if kind is IntentKind.BUTTON_DOWN:
            self._mouse.press(self._buttons[intent.button])
            self._pressed.add(intent.button)
        elif kind is IntentKind.BUTTON_UP:
            self._mouse.release(self._buttons[intent.button])
            self._pressed.discard(intent.button)
        elif kind is IntentKind.SCROLL:
            self._mouse.scroll(int(intent.x), int(intent.y))
        elif kind is IntentKind.COMMAND and intent.command is not None:
            if intent.command in MOUSE_COMMANDS:
                button, count = MOUSE_COMMANDS[intent.command]
                self._mouse.click(self._buttons[button], count)
                return
            key = self._keymap.get(intent.command)
            if key is not None:
                self._keyboard.press(key)
                self._keyboard.release(key)

    def close(self) -> None:
        if self._glide is not None:
            self._glide.stop()
        for button in list(self._pressed):
            try:
                self._mouse.release(self._buttons[button])
            except Exception:
                log.debug("Could not release %s button", button)
        self._pressed.clear()
