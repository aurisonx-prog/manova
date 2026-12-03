"""Roku players and Roku TVs through the External Control Protocol (HTTP, port 8060).

Requires "Control by mobile apps" to be enabled in the Roku network settings.
"""

from __future__ import annotations

import urllib.request

from horizonx.config import RokuOutputConfig
from horizonx.core.types import Command, Intent, IntentKind
from horizonx.outputs.base import OutputError, ThreadedSink

ROKU_KEYS: dict[Command, str] = {
    Command.UP: "Up",
    Command.DOWN: "Down",
    Command.LEFT: "Left",
    Command.RIGHT: "Right",
    Command.SELECT: "Select",
    Command.BACK: "Back",
    Command.HOME: "Home",
    Command.MENU: "Info",
    Command.PLAY_PAUSE: "Play",
    Command.VOLUME_UP: "VolumeUp",
    Command.VOLUME_DOWN: "VolumeDown",
    Command.MUTE: "VolumeMute",
    Command.NEXT_TRACK: "Fwd",
    Command.PREVIOUS_TRACK: "Rev",
}


def keypress_url(base_url: str, command: Command) -> str:
    return f"{base_url}/keypress/{ROKU_KEYS[command]}"


class RokuSink(ThreadedSink):
    name = "roku"
    commands = frozenset(ROKU_KEYS)

    def __init__(self, cfg: RokuOutputConfig) -> None:
        super().__init__()
        if not cfg.host:
            raise OutputError("outputs.roku.host is empty: set the IP address of the Roku")
        self.base_url = f"http://{cfg.host}:{cfg.port}"

    def send(self, intent: Intent) -> None:
        if intent.kind is not IntentKind.COMMAND or intent.command not in ROKU_KEYS:
            return
        request = urllib.request.Request(keypress_url(self.base_url, intent.command), data=b"", method="POST")
        with urllib.request.urlopen(request, timeout=2):
            pass
