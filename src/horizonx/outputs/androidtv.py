"""Android TV / Google TV through the Android TV Remote protocol v2.

This is the protocol of the Google TV mobile app: no developer mode, no ADB,
and a key reaches the TV in milliseconds instead of the 0.2 to 0.5 s of
`adb shell input`. The TV trusts a client certificate after a one-time pairing
with a code shown on screen (`horizonx pair androidtv --host IP`); the
certificate and its key are kept in ~/.horizonx/.

EXPERIMENTAL: built on the androidtvremote2 library (the one Home Assistant
uses) and tested against a simulated TV, not yet on a real one. Needs the
optional dependencies: pip install "horizonx[tv]".
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import logging
import queue
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from horizonx.config import AndroidTvOutputConfig
from horizonx.core.types import Command, Intent, IntentKind
from horizonx.outputs.base import OutputError, ThreadedSink

log = logging.getLogger(__name__)

# names from the RemoteKeyCode enum of the protocol (same numbers as Android key codes)
ANDROID_TV_KEYS: dict[Command, str] = {
    Command.UP: "KEYCODE_DPAD_UP",
    Command.DOWN: "KEYCODE_DPAD_DOWN",
    Command.LEFT: "KEYCODE_DPAD_LEFT",
    Command.RIGHT: "KEYCODE_DPAD_RIGHT",
    Command.SELECT: "KEYCODE_DPAD_CENTER",
    Command.BACK: "KEYCODE_BACK",
    Command.HOME: "KEYCODE_HOME",
    Command.MENU: "KEYCODE_MENU",
    Command.PLAY_PAUSE: "KEYCODE_MEDIA_PLAY_PAUSE",
    Command.VOLUME_UP: "KEYCODE_VOLUME_UP",
    Command.VOLUME_DOWN: "KEYCODE_VOLUME_DOWN",
    Command.MUTE: "KEYCODE_VOLUME_MUTE",
    Command.NEXT_TRACK: "KEYCODE_MEDIA_NEXT",
    Command.PREVIOUS_TRACK: "KEYCODE_MEDIA_PREVIOUS",
}
INSTALL_HINT = 'pip install "horizonx[tv]"'
RETRY_DELAYS_S = (1.0, 2.0, 5.0, 10.0, 30.0)  # first connection while the TV is off or unreachable
HANG_UPS = (ConnectionResetError, ConnectionAbortedError)  # the TV answered, then dropped the connection


@dataclass(frozen=True)
class RemoteApi:
    """The parts of androidtvremote2 this output uses (tests pass fakes)."""

    remote: Callable[..., Any]  # AndroidTVRemote
    cannot_connect: type[Exception]
    connection_closed: type[Exception]
    invalid_auth: type[Exception]


def load_api() -> RemoteApi:
    try:
        import androidtvremote2 as atv
    except ImportError as exc:
        raise OutputError(f"The androidtv output needs the androidtvremote2 library: {INSTALL_HINT}") from exc
    return RemoteApi(atv.AndroidTVRemote, atv.CannotConnect, atv.ConnectionClosed, atv.InvalidAuth)


def credential_paths(cfg: AndroidTvOutputConfig) -> tuple[Path, Path]:
    """Client certificate and private key: one identity, paired once with each TV."""
    base = Path.home() / ".horizonx"
    cert = Path(cfg.cert_file) if cfg.cert_file else base / "androidtv-cert.pem"
    key = Path(cfg.key_file) if cfg.key_file else base / "androidtv-key.pem"
    return cert, key


def pair_command(host: str) -> str:
    return f"horizonx pair androidtv --host {host}"


def create_remote(api: RemoteApi, cfg: AndroidTvOutputConfig, loop: asyncio.AbstractEventLoop) -> Any:
    cert, key = credential_paths(cfg)
    return api.remote(
        cfg.name, str(cert), str(key), cfg.host,
        api_port=cfg.api_port, pair_port=cfg.pair_port, loop=loop,
        enable_ime=False,  # keys only: with IME some TVs show "Use keyboard on mobile device"
    )


class AndroidTvSink(ThreadedSink):
    name = "androidtv"
    commands = frozenset(ANDROID_TV_KEYS)

    def __init__(self, cfg: AndroidTvOutputConfig, api: RemoteApi | None = None) -> None:
        super().__init__()
        if not cfg.host:
            raise OutputError("outputs.androidtv.host is empty: set the IP address of the TV")
        self.cfg = cfg
        self.api = api or load_api()
        cert, key = credential_paths(cfg)
        if not (cert.exists() and key.exists()):
            raise OutputError(f"Android TV {cfg.host} is not paired yet (no {cert}): run `{pair_command(cfg.host)}`")
        self.retry_delays = RETRY_DELAYS_S
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wake: asyncio.Event | None = None
        self._remote: Any = None
        self._online = False
        self._warned_offline = False
        self._finished = False

    @property
    def connected(self) -> bool:
        return self._online

    def handle(self, intent: Intent) -> None:
        if self._finished:
            return
        super().handle(intent)  # queue it: the vision loop never waits for the TV
        self._wake_up()

    def _wake_up(self) -> None:
        loop, wake = self._loop, self._wake
        if loop is not None and wake is not None:
            with contextlib.suppress(RuntimeError):  # the loop has just closed
                loop.call_soon_threadsafe(wake.set)

    def _run(self) -> None:
        # androidtvremote2 is asyncio-based: the worker thread runs its event loop,
        # which also answers the pings the TV sends between two commands
        try:
            asyncio.run(self._main())
        except Exception:
            log.exception("androidtv output stopped")
        finally:
            self._finished = True

    async def _main(self) -> None:
        self._wake = asyncio.Event()
        self._loop = asyncio.get_running_loop()
        self._remote = create_remote(self.api, self.cfg, self._loop)
        self._remote.add_is_available_updated_callback(self._on_available)
        connecting = asyncio.create_task(self._connect())
        try:
            while not self._stop.is_set():
                batch = self._take_batch()
                if batch:
                    try:
                        self.send_batch(batch)
                    except Exception:
                        log.exception("androidtv output failed to send %d intent(s)", len(batch))
                    continue
                self._wake.clear()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._wake.wait(), timeout=0.5)
        finally:
            self._loop = None
            connecting.cancel()
            self._remote.disconnect()

    def _take_batch(self) -> list[Intent]:
        batch: list[Intent] = []
        while True:
            try:
                batch.append(self._queue.get_nowait())
            except queue.Empty:
                return batch

    async def _connect(self) -> None:
        """First connection, retried while the TV is off; after that the library reconnects."""
        host = self.cfg.host
        for attempt in itertools.count():
            try:
                await self._remote.async_connect()
            except self.api.invalid_auth:
                log.error("Android TV %s does not trust this client: run `%s`", host, pair_command(host))
                return
            except (self.api.cannot_connect, self.api.connection_closed) as exc:
                # A TV that refuses the certificate does not always say so: the library only reports
                # an invalid pairing on a TLS error, but the refusal can arrive as a reset (TLS 1.2
                # on Windows) or a plain hang-up (TLS 1.3)
                if isinstance(exc, self.api.connection_closed) or isinstance(exc.__cause__, HANG_UPS):
                    problem = f"Android TV {host} hung up ({exc})"
                    advice = f" Never paired with this PC? Run `{pair_command(host)}`"
                else:
                    problem, advice = f"Cannot reach Android TV {host} ({exc})", " Is it on, and on the same network?"
                await self._retry_later(attempt, problem, advice)
                continue
            except Exception:
                log.exception("Cannot connect to Android TV %s", host)
                return
            self._online = True
            self._warned_offline = False
            log.info("Connected to Android TV %s", host)
            self._remote.keep_reconnecting(self._on_invalid_auth)
            return

    async def _retry_later(self, attempt: int, problem: str, advice: str = "") -> None:
        level = logging.WARNING if attempt == 0 else logging.DEBUG  # one warning, not one per attempt
        log.log(level, "%s, retrying in the background.%s", problem, advice)
        await asyncio.sleep(self.retry_delays[min(attempt, len(self.retry_delays) - 1)])

    def _on_available(self, available: bool) -> None:
        self._online = available
        if available:
            self._warned_offline = False
            log.info("Reconnected to Android TV %s", self.cfg.host)
        else:
            log.warning("Lost the connection to Android TV %s, reconnecting", self.cfg.host)

    def _on_invalid_auth(self) -> None:
        self._online = False
        log.error("Android TV %s no longer trusts this client: run `%s`", self.cfg.host, pair_command(self.cfg.host))

    def send(self, intent: Intent) -> None:
        if intent.kind is not IntentKind.COMMAND or intent.command not in ANDROID_TV_KEYS:
            return
        if self._online:
            try:
                self._remote.send_key_command(ANDROID_TV_KEYS[intent.command])  # buffered, never blocks
                return
            except self.api.connection_closed:
                self._online = False
        if not self._warned_offline:
            self._warned_offline = True
            log.warning("Android TV %s is not connected: commands are dropped until it is back", self.cfg.host)

    def close(self) -> None:
        self._stop.set()
        self._wake_up()
        super().close()


def pair(
    cfg: AndroidTvOutputConfig,
    read_code: Callable[[str], str] = input,
    say: Callable[[str], None] = print,
    api: RemoteApi | None = None,
    attempts: int = 3,
) -> None:
    """One-time pairing: the TV shows a 6-character code that the user types here."""
    if not cfg.host:
        raise OutputError("Give the address of the TV: horizonx pair androidtv --host IP")
    api = api or load_api()
    cert, key = credential_paths(cfg)
    for path in (cert, key):
        path.parent.mkdir(parents=True, exist_ok=True)
    # the loop only runs inside runner.run(): while the user types the code nothing
    # waits on a background thread, so Ctrl+C stops the command at once
    with asyncio.Runner() as runner:
        remote = create_remote(api, cfg, runner.get_loop())
        try:
            if runner.run(remote.async_generate_cert_if_missing()):
                say(f"New client certificate: {cert}")
            try:
                tv_name, _mac = runner.run(remote.async_get_name_and_mac())
                runner.run(remote.async_start_pairing())
            except (api.cannot_connect, api.connection_closed) as exc:
                raise OutputError(
                    f"Cannot start pairing with {cfg.host}:{cfg.pair_port} ({exc or type(exc).__name__}): "
                    "check the address, and that the TV is on and on the same network"
                ) from exc
            say(f'"{tv_name}" now shows a 6-character code.')
            for attempt in range(1, attempts + 1):
                try:
                    code = "".join(read_code("Code shown on the TV (Enter to cancel): ").split())
                except EOFError:
                    code = ""
                if not code:
                    raise OutputError("Pairing cancelled")
                try:
                    runner.run(remote.async_finish_pairing(code))
                    break
                except api.invalid_auth as exc:
                    if attempt == attempts:
                        raise OutputError(f"Pairing failed: {exc}") from exc
                    say(f"Wrong code ({exc}), try again.")
                except api.connection_closed as exc:
                    raise OutputError(f"The TV ended the pairing ({exc}): run the command again") from exc
            try:
                runner.run(remote.async_connect())
            except api.invalid_auth as exc:
                raise OutputError("The TV still refuses this client: run the command again") from exc
            except (api.cannot_connect, api.connection_closed) as exc:
                say(f"Paired, but the control port {cfg.api_port} did not answer yet ({exc}).")
        finally:
            remote.disconnect()
