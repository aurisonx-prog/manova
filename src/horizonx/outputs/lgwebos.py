"""LG webOS TVs through SSAP, the local WebSocket API of the LG ThinQ app.

D-pad keys go through the pointer input socket, like the Magic Remote; media
and volume through SSAP requests. In desktop mode the hand can also move the
Magic Remote cursor and click. The first connection shows a prompt on the TV;
the client key it returns is saved in ~/.horizonx/ so later connections are
silent (`horizonx pair lgwebos --host IP` does it ahead of time).

EXPERIMENTAL: written from the protocol as implemented by aiowebostv (Home
Assistant) and tested against a simulated TV, not yet on a real one.
"""

from __future__ import annotations

import contextlib
import inspect
import itertools
import json
import logging
import math
import re
import ssl
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from websockets.exceptions import WebSocketException

from horizonx.config import LgWebOsOutputConfig
from horizonx.core.types import Command, Intent, IntentKind
from horizonx.outputs.base import OutputError, ThreadedSink

log = logging.getLogger(__name__)

SECURE_PORT = 3001  # wss: the only port recent firmware keeps open
PLAIN_PORT = 3000  # ws: older models
OPEN_TIMEOUT_S = 5.0
REPLY_TIMEOUT_S = 3.0
PROMPT_TIMEOUT_S = 60.0  # time left to accept the connection on the TV
RETRY_S = 10.0  # between two connection attempts while the TV is off or unreachable
UI_SIZE = (1920, 1080)  # webOS draws its interface and cursor in 1080p, even on 4K panels
NEW_STROKE_S = 0.5  # moves further apart start a new stroke: the TV cursor does not jump

LG_BUTTONS: dict[Command, str] = {
    Command.UP: "UP",
    Command.DOWN: "DOWN",
    Command.LEFT: "LEFT",
    Command.RIGHT: "RIGHT",
    Command.SELECT: "ENTER",
    Command.BACK: "BACK",
    Command.HOME: "HOME",
    Command.MENU: "MENU",
}
LG_REQUESTS: dict[Command, str] = {
    Command.VOLUME_UP: "audio/volumeUp",
    Command.VOLUME_DOWN: "audio/volumeDown",
    Command.NEXT_TRACK: "media.controls/fastForward",
    Command.PREVIOUS_TRACK: "media.controls/rewind",
}
TOGGLES = frozenset({Command.MUTE, Command.PLAY_PAUSE})  # SSAP has no toggle: read the TV state first
CLICKS: dict[Command, int] = {Command.CLICK: 1, Command.DOUBLE_CLICK: 2}

INPUT_SOCKET_URI = "com.webos.service.networkinput/getPointerInputSocket"
AUDIO_STATUS_URI = "audio/getStatus"
MEDIA_STATE_URI = "com.webos.media/getForegroundAppInfo"

# permissions asked at registration, the set aiowebostv (Home Assistant) asks for
PERMISSIONS = (
    "APP_TO_APP", "CLOSE", "CONTROL_AUDIO", "CONTROL_DISPLAY", "CONTROL_INPUT_JOYSTICK",
    "CONTROL_INPUT_MEDIA_PLAYBACK", "CONTROL_INPUT_MEDIA_RECORDING", "CONTROL_INPUT_TEXT",
    "CONTROL_INPUT_TV", "CONTROL_MOUSE_AND_KEYBOARD", "CONTROL_POWER", "CONTROL_TV_SCREEN",
    "LAUNCH", "LAUNCH_WEBAPP", "READ_APP_STATUS", "READ_COUNTRY_INFO", "READ_CURRENT_CHANNEL",
    "READ_INPUT_DEVICE_LIST", "READ_INSTALLED_APPS", "READ_LGE_SDX", "READ_LGE_TV_INPUT_EVENTS",
    "READ_NETWORK_STATE", "READ_NOTIFICATIONS", "READ_POWER_STATE", "READ_RUNNING_APPS",
    "READ_SETTINGS", "READ_TV_CHANNEL_LIST", "READ_TV_CURRENT_TIME", "READ_UPDATE_INFO", "SEARCH",
    "TEST_OPEN", "TEST_PROTECTED", "TEST_SECURE", "UPDATE_FROM_REMOTE_APP",
    "WRITE_NOTIFICATION_ALERT", "WRITE_NOTIFICATION_TOAST", "WRITE_SETTINGS",
)


class RegistrationError(OutputError):
    """The TV refused HorizonX (prompt declined, key revoked)."""


def register_message(client_key: str = "") -> str:
    payload: dict[str, Any] = {
        "forcePairing": False,
        "pairingType": "PROMPT",
        "manifest": {"appVersion": "1.1", "manifestVersion": 1, "permissions": list(PERMISSIONS)},
    }
    if client_key:
        payload["client-key"] = client_key
    return json.dumps({"type": "register", "id": "register_0", "payload": payload})


def request_message(uid: int | str, uri: str, payload: dict[str, Any] | None = None) -> str:
    return json.dumps({"id": uid, "type": "request", "uri": f"ssap://{uri}", "payload": payload or {}})


# pointer input socket: plain-text messages ending with an empty line
def button_message(name: str) -> str:
    return f"type:button\nname:{name}\n\n"


def move_message(dx: int, dy: int, drag: bool = False) -> str:
    return f"type:move\ndx:{dx}\ndy:{dy}\ndown:{int(drag)}\n\n"


def scroll_message(dx: int, dy: int) -> str:
    return f"type:scroll\ndx:{dx}\ndy:{dy}\n\n"


CLICK_MESSAGE = "type:click\n\n"


def mute_state(status: dict[str, Any] | None) -> bool | None:
    """Mute flag of an audio/getStatus reply: top level on older firmware, in volumeStatus on newer."""
    if not status:
        return None
    for source in (status, status.get("volumeStatus") or {}):
        for key in ("mute", "muteStatus"):
            if isinstance(source.get(key), bool):
                return bool(source[key])
    return None


def default_key_path(host: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", host)  # IPv6 colons are not allowed in Windows file names
    return Path.home() / ".horizonx" / f"lgwebos-{safe}.key"


def open_socket(url: str, timeout: float) -> Any:
    """Blocking WebSocket client (websockets library), for the worker thread."""
    from websockets.sync.client import connect

    kwargs: dict[str, Any] = {"open_timeout": timeout, "compression": None}
    params = inspect.signature(connect).parameters
    if "proxy" in params:
        kwargs["proxy"] = None  # websockets >= 15 would follow the system proxy, even to a LAN address
    if "legacy" in params:
        kwargs["legacy"] = True  # websockets >= 17: a connection kept open outside a `with` block
    if url.startswith("wss://"):
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE  # TVs use a self-signed certificate (local network only)
        kwargs["ssl"] = context
    return connect(url, **kwargs)


class LgWebOsSink(ThreadedSink):
    name = "lgwebos"

    def __init__(self, cfg: LgWebOsOutputConfig, open_socket: Callable[[str, float], Any] = open_socket) -> None:
        super().__init__()
        if not cfg.host:
            raise OutputError("outputs.lgwebos.host is empty: set the IP address of the TV")
        self.cfg = cfg
        self.key_path = Path(cfg.key_file) if cfg.key_file else default_key_path(cfg.host)
        self.supports_pointer = cfg.pointer
        self.commands = frozenset(LG_BUTTONS) | frozenset(LG_REQUESTS) | TOGGLES | (frozenset(CLICKS) if cfg.pointer else frozenset())
        netloc = f"[{cfg.host}]" if ":" in cfg.host else cfg.host
        self.urls = [f"wss://{netloc}:{SECURE_PORT}", f"ws://{netloc}:{PLAIN_PORT}"]
        self.model = ""
        self.clock: Callable[[], float] = time.monotonic
        self._open = open_socket
        self._ws: Any = None  # SSAP requests and replies
        self._input: Any = None  # pointer input socket: keys and cursor
        self._ids = itertools.count(1)
        self._retry_at = 0.0
        self._warned = False
        self._playing = False
        self._media_state = True  # False once the TV has said it cannot report it
        self._last_xy: tuple[float, float] | None = None
        self._last_move_t = -math.inf
        self._pending = [0.0, 0.0]  # cursor travel not sent yet, in TV pixels
        self._pressed = False
        self._dragged = False

    # ------------------------------------------------------------------ connection

    @property
    def connected(self) -> bool:
        return self._ws is not None

    def connect(self, prompt_timeout: float = PROMPT_TIMEOUT_S, fresh: bool = False) -> None:
        """Open both sockets. Without a saved key (or with `fresh`) the TV asks the user first."""
        self.disconnect()
        ws = self._open_main()
        try:
            self._register(ws, prompt_timeout, "" if fresh else self._load_key())
            reply = self._call(ws, INPUT_SOCKET_URI)
            path = (reply or {}).get("socketPath")
            if not path:
                raise OutputError("The LG TV did not open its pointer input socket")
            self._input = self._open_input(str(path))
        except BaseException:
            with contextlib.suppress(Exception):
                ws.close()
            raise
        self._ws = ws
        self._warned = False
        log.info("Connected to LG TV %s%s", self.cfg.host, f" ({self.model})" if self.model else "")

    def pair(self, timeout: float = PROMPT_TIMEOUT_S) -> Path:
        """Register now (accept the prompt on the TV) and keep the key for later runs."""
        try:
            self.connect(prompt_timeout=timeout, fresh=True)
        finally:
            self.disconnect()
        return self.key_path

    def disconnect(self) -> None:
        for sock in (self._input, self._ws):
            if sock is not None:
                with contextlib.suppress(Exception):
                    sock.close()
        self._ws = self._input = None

    def _open_main(self) -> Any:
        errors = []
        for url in list(self.urls):
            try:
                ws = self._open(url, OPEN_TIMEOUT_S)
            except Exception as exc:  # port closed, TLS or HTTP handshake refused, timeout
                errors.append(f"{url}: {exc or type(exc).__name__}")
                continue
            self.urls.remove(url)
            self.urls.insert(0, url)  # the next connection tries it first
            return ws
        raise ConnectionError("; ".join(errors))

    def _open_input(self, path: str) -> Any:
        try:
            return self._open(path, OPEN_TIMEOUT_S)
        except Exception:
            # some firmware reports a ws:// path while only the TLS port is open
            secure = re.sub(rf"^ws://([^/]+):{PLAIN_PORT}/", rf"wss://\1:{SECURE_PORT}/", path)
            if secure == path:
                raise
            return self._open(secure, OPEN_TIMEOUT_S)

    def _register(self, ws: Any, prompt_timeout: float, key: str) -> None:
        # hello and system info before registering, in the order aiowebostv uses:
        # recent firmware only answers the system info at this point
        ws.send(json.dumps({"id": "hello", "type": "hello", "payload": {}}))
        with contextlib.suppress(TimeoutError):
            self._receive(ws, lambda m: m.get("id") == "hello" or m.get("type") == "hello", REPLY_TIMEOUT_S)
        ws.send(request_message("get_sys_info", "system/getSystemInfo"))
        with contextlib.suppress(TimeoutError):
            info = self._receive(ws, lambda m: m.get("id") == "get_sys_info", REPLY_TIMEOUT_S)
            self.model = str((info.get("payload") or {}).get("modelName") or "")

        def is_registration(msg: dict[str, Any]) -> bool:
            return msg.get("id") == "register_0" or msg.get("type") == "registered"

        ws.send(register_message(key))
        reply = self._receive(ws, is_registration, REPLY_TIMEOUT_S)
        if reply.get("type") == "response" and (reply.get("payload") or {}).get("pairingType") == "PROMPT":
            log.warning("Accept the HorizonX request on the LG TV %s with its remote control", self.cfg.host)
            try:
                reply = self._receive(ws, is_registration, prompt_timeout)
            except TimeoutError:
                raise RegistrationError(f"The request was not accepted on the LG TV {self.cfg.host} in time") from None
        if reply.get("type") != "registered":
            raise RegistrationError(f"The LG TV {self.cfg.host} refused HorizonX ({reply.get('error') or reply.get('type')})")
        new_key = str((reply.get("payload") or {}).get("client-key") or "")
        if new_key and new_key != key:
            self.key_path.parent.mkdir(parents=True, exist_ok=True)
            self.key_path.write_text(new_key, encoding="utf-8")
            log.info("LG TV %s accepted HorizonX: key saved to %s", self.cfg.host, self.key_path)

    def _load_key(self) -> str:
        try:
            return self.key_path.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            return ""

    @staticmethod
    def _receive(ws: Any, match: Callable[[dict[str, Any]], bool], timeout: float) -> dict[str, Any]:
        """Next message accepted by `match`; others (late replies, notifications) are skipped."""
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("the LG TV did not answer")
            try:
                msg = json.loads(ws.recv(timeout=remaining))
            except ValueError:
                continue
            if isinstance(msg, dict) and match(msg):
                return msg

    def _call(self, ws: Any, uri: str, payload: dict[str, Any] | None = None, quiet: bool = False) -> dict[str, Any] | None:
        """One SSAP request: the reply payload, or None when the TV answers with an error or not at all."""
        uid = next(self._ids)
        ws.send(request_message(uid, uri, payload))
        level = logging.DEBUG if quiet else logging.WARNING
        try:
            reply = self._receive(ws, lambda m: str(m.get("id")) == str(uid), REPLY_TIMEOUT_S)
        except TimeoutError:
            log.log(level, "LG TV %s did not answer %s", self.cfg.host, uri)
            return None
        if reply.get("type") == "error":
            log.log(level, "LG TV %s refused %s: %s", self.cfg.host, uri, reply.get("error"))
            return None
        return reply.get("payload") or {}

    def _ensure_connected(self) -> bool:
        if self._ws is not None:
            return True
        if self.clock() < self._retry_at:
            return False
        try:
            self.connect()
            return True
        except RegistrationError as exc:
            self._retry_at = math.inf  # asking again would show the prompt again and again
            log.error("%s: run `horizonx pair lgwebos --host %s`", exc, self.cfg.host)
        except Exception as exc:
            self._retry_at = self.clock() + RETRY_S
            level = logging.DEBUG if self._warned else logging.WARNING
            self._warned = True
            log.log(level, "Cannot reach LG TV %s (%s): commands are dropped, next try in %.0f s", self.cfg.host, exc, RETRY_S)
        return False

    def _with_connection(self, action: Callable[[], Any]) -> None:
        """Run `action` on the open sockets; reconnect once if the TV closed them."""
        for attempt in (1, 2):
            if not self._ensure_connected():
                return
            try:
                action()
                return
            except (OSError, WebSocketException) as exc:
                self.disconnect()
                if attempt == 2:
                    log.warning("LG TV %s: command lost (%s)", self.cfg.host, exc)

    # ------------------------------------------------------------------ intents

    def on_start(self) -> None:
        self._ensure_connected()

    def handle(self, intent: Intent) -> None:
        if intent.kind is IntentKind.POINTER_MOVE and self._ws is None:
            return  # cursor moves only matter live: skip them while (re)connecting
        super().handle(intent)

    def send_batch(self, intents: list[Intent]) -> None:
        for intent in intents:
            self.send(intent)
        self._flush_move()  # consecutive moves leave as one message

    def send(self, intent: Intent) -> None:
        if intent.kind is IntentKind.POINTER_MOVE:
            self._accumulate(intent.x, intent.y)
            return
        self._flush_move()  # keep the order: move, then click
        if intent.kind is IntentKind.COMMAND:
            if intent.command is not None:
                self._command(intent.command)
        elif intent.kind is IntentKind.SCROLL:
            self._pointer(scroll_message(int(intent.x), -int(intent.y)))  # intent: y > 0 scrolls up
        elif intent.button == "left":
            if intent.kind is IntentKind.BUTTON_DOWN:
                self._pressed, self._dragged = True, False
            elif self._pressed:
                self._pressed = False
                # a pinch without travel is a click; after a drag, a still move releases the button
                self._pointer(move_message(0, 0) if self._dragged else CLICK_MESSAGE)

    def _command(self, command: Command) -> None:
        if command in LG_BUTTONS:
            self._pointer(button_message(LG_BUTTONS[command]))
        elif command in LG_REQUESTS:
            self._with_connection(lambda: self._call(self._ws, LG_REQUESTS[command]))
        elif command is Command.MUTE:
            self._with_connection(self._toggle_mute)
        elif command is Command.PLAY_PAUSE:
            self._with_connection(self._play_pause)
        elif command in CLICKS and self.cfg.pointer:
            for _ in range(CLICKS[command]):
                self._pointer(CLICK_MESSAGE)

    def _pointer(self, message: str) -> None:
        self._with_connection(lambda: self._input.send(message))

    def _toggle_mute(self) -> None:
        muted = mute_state(self._call(self._ws, AUDIO_STATUS_URI, quiet=True))
        if muted is None:  # unknown state: the MUTE key of the remote toggles it on the TV side
            self._input.send(button_message("MUTE"))
        else:
            self._call(self._ws, "audio/setMute", {"mute": not muted})

    def _play_pause(self) -> None:
        playing = self._media_playing()
        if playing is None:  # the TV cannot tell: alternate, like a remote with two keys
            playing = self._playing
        self._playing = not playing
        self._call(self._ws, "media.controls/pause" if playing else "media.controls/play")

    def _media_playing(self) -> bool | None:
        if not self._media_state:
            return None
        reply = self._call(self._ws, MEDIA_STATE_URI, quiet=True)
        if reply is None:
            self._media_state = False  # older firmware: do not ask on every press
            return None
        states = [app.get("playState") for app in reply.get("foregroundAppInfo") or [] if isinstance(app, dict)]
        return "playing" in states if states else None

    def _accumulate(self, x: float, y: float) -> None:
        now = self.clock()
        last, self._last_xy = self._last_xy, (x, y)
        new_stroke = now - self._last_move_t > NEW_STROKE_S
        self._last_move_t = now
        if last is None or new_stroke:  # the TV cursor stays where it is, like a lifted mouse
            return
        speed = self.cfg.pointer_speed
        self._pending[0] += (x - last[0]) * UI_SIZE[0] * speed
        self._pending[1] += (y - last[1]) * UI_SIZE[1] * speed

    def _flush_move(self) -> None:
        dx, dy = int(self._pending[0]), int(self._pending[1])  # the fraction waits for the next move
        if not (dx or dy):
            return
        self._pending[0] -= dx
        self._pending[1] -= dy
        if self._pressed:
            self._dragged = True
        self._pointer(move_message(dx, dy, drag=self._pressed))

    def close(self) -> None:
        super().close()
        self.disconnect()
