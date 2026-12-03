"""Samsung Tizen TVs (2016 and later) through the local remote-control WebSocket API.

EXPERIMENTAL: written from the public protocol, not yet tested on a real TV.
The first connection shows an "Allow" prompt on the TV; the token it returns
is saved so later connections are silent.
"""

from __future__ import annotations

import base64
import inspect
import json
import logging
import ssl
import urllib.parse
from pathlib import Path
from typing import Any

from horizonx.config import SamsungOutputConfig
from horizonx.core.types import Command, Intent, IntentKind
from horizonx.outputs.base import OutputError, ThreadedSink

log = logging.getLogger(__name__)

SAMSUNG_KEYS: dict[Command, str] = {
    Command.UP: "KEY_UP",
    Command.DOWN: "KEY_DOWN",
    Command.LEFT: "KEY_LEFT",
    Command.RIGHT: "KEY_RIGHT",
    Command.SELECT: "KEY_ENTER",
    Command.BACK: "KEY_RETURN",
    Command.HOME: "KEY_HOME",
    Command.MENU: "KEY_MENU",
    Command.VOLUME_UP: "KEY_VOLUP",
    Command.VOLUME_DOWN: "KEY_VOLDOWN",
    Command.MUTE: "KEY_MUTE",
    Command.NEXT_TRACK: "KEY_FF",
    Command.PREVIOUS_TRACK: "KEY_REWIND",
}


def key_message(key: str) -> str:
    return json.dumps(
        {
            "method": "ms.remote.control",
            "params": {"Cmd": "Click", "DataOfCmd": key, "Option": "false", "TypeOfRemote": "SendRemoteKey"},
        }
    )


class SamsungSink(ThreadedSink):
    name = "samsung"
    commands = frozenset(SAMSUNG_KEYS) | {Command.PLAY_PAUSE}

    def __init__(self, cfg: SamsungOutputConfig) -> None:
        super().__init__()
        if not cfg.host:
            raise OutputError("outputs.samsung.host is empty: set the IP address of the TV")
        self.cfg = cfg
        self.token_path = Path(cfg.token_file) if cfg.token_file else Path.home() / ".horizonx" / f"samsung-{cfg.host}.token"
        self._ws: Any = None
        self._playing = False

    def url(self, token: str = "") -> str:
        scheme = "wss" if self.cfg.secure else "ws"
        name = base64.b64encode(self.cfg.name.encode()).decode()
        url = f"{scheme}://{self.cfg.host}:{self.cfg.port}/api/v2/channels/samsung.remote.control?name={urllib.parse.quote(name)}"
        return url + (f"&token={urllib.parse.quote(token)}" if token else "")

    def on_start(self) -> None:
        self._connect()

    def _connect(self) -> None:
        from websockets.sync.client import connect

        token = self.token_path.read_text(encoding="utf-8").strip() if self.token_path.exists() else ""
        kwargs: dict[str, Any] = {"open_timeout": 5}
        params = inspect.signature(connect).parameters
        if "proxy" in params:
            kwargs["proxy"] = None  # websockets >= 15 would follow the system proxy, even to a LAN address
        if "legacy" in params:
            kwargs["legacy"] = True  # websockets >= 17: a connection kept open outside a `with` block
        if self.cfg.secure:
            context = ssl.create_default_context()
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE  # TVs use a self-signed certificate (local network only)
            kwargs["ssl"] = context
        ws = connect(self.url(token), **kwargs)
        reply = json.loads(ws.recv(timeout=30))  # first time: accept the prompt on the TV
        if reply.get("event") != "ms.channel.connect":
            ws.close()
            raise OutputError(f"The Samsung TV refused the connection ({reply.get('event')})")
        new_token = (reply.get("data") or {}).get("token")
        if new_token and new_token != token:
            self.token_path.parent.mkdir(parents=True, exist_ok=True)
            self.token_path.write_text(str(new_token), encoding="utf-8")
        self._ws = ws
        log.info("Connected to Samsung TV %s", self.cfg.host)

    def key_for(self, command: Command) -> str | None:
        if command is Command.PLAY_PAUSE:  # no single toggle key: alternate play and pause
            self._playing = not self._playing
            return "KEY_PLAY" if self._playing else "KEY_PAUSE"
        return SAMSUNG_KEYS.get(command)

    def send(self, intent: Intent) -> None:
        if intent.kind is not IntentKind.COMMAND or intent.command is None:
            return
        key = self.key_for(intent.command)
        if key is None:
            return
        for attempt in range(2):
            try:
                if self._ws is None:
                    self._connect()
                self._ws.send(key_message(key))
                return
            except Exception:
                self._ws = None
                if attempt:
                    raise

    def close(self) -> None:
        super().close()
        if self._ws is not None:
            try:
                self._ws.close()
            except Exception:
                log.debug("Samsung socket already closed")
