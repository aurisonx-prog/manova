"""Local WebSocket API for UI apps (the HorizonX app, the reference viewer...).

    http://127.0.0.1:8765/     reference viewer (live hand, gestures, controls)
    ws://127.0.0.1:8765/ws     JSON protocol, see docs/PROTOCOL.md

Runs its own asyncio loop on a background thread. Engine -> clients goes
through the event bus; clients -> engine goes through Engine.submit().
"""

from __future__ import annotations

import asyncio
import hmac
import ipaddress
import json
import logging
import secrets
import threading
from http import HTTPStatus
from importlib import resources
from typing import Any
from urllib.parse import parse_qs

from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response

from horizonx.config import ServerConfig
from horizonx.core.events import EventBus
from horizonx.server.protocol import (
    DEFAULT_TOPICS,
    ENGINE_COMMANDS,
    TOPICS,
    ProtocolError,
    hello_message,
    validate_engine_command,
)

log = logging.getLogger(__name__)

TAURI_ORIGINS = ("tauri://localhost", "http://tauri.localhost", "https://tauri.localhost")


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _dumps(obj: Any) -> str:
    return json.dumps(obj, separators=(",", ":"))


class _Client:
    def __init__(self, ws: ServerConnection) -> None:
        self.ws = ws
        self.topics: set[str] = set(DEFAULT_TOPICS)
        self.queue: asyncio.Queue[str] = asyncio.Queue(maxsize=256)

    def push(self, message: str) -> None:
        if self.queue.full():  # slow client: drop the oldest message
            try:
                self.queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        self.queue.put_nowait(message)


class WsServer:
    def __init__(self, cfg: ServerConfig, engine: Any, bus: EventBus) -> None:
        self.cfg = cfg
        self.engine = engine
        self.bus = bus
        # a server reachable from the network always requires a token
        self.token = cfg.token or ("" if is_loopback(cfg.host) else secrets.token_urlsafe(12))
        self.port = cfg.port
        self._clients: dict[ServerConnection, _Client] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop_future: asyncio.Future[None] | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._error: BaseException | None = None
        self._viewer = resources.files("horizonx.server").joinpath("viewer.html").read_text(encoding="utf-8")

    @property
    def allowed_origins(self) -> set[str]:
        hosts = {"127.0.0.1", "localhost", self.cfg.host}
        return {f"http://{h}:{self.port}" for h in hosts} | set(TAURI_ORIGINS) | set(self.cfg.extra_origins)

    @property
    def url(self) -> str:
        host = "127.0.0.1" if self.cfg.host in ("0.0.0.0", "::", "") else self.cfg.host
        return f"http://{host}:{self.port}/" + (f"?token={self.token}" if self.token else "")

    @property
    def preview_wanted(self) -> bool:
        return any("preview" in c.topics for c in list(self._clients.values()))

    # ------------------------------------------------------------ lifecycle
    def start(self) -> None:
        self._thread = threading.Thread(target=self._thread_main, name="ws-server", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout=10):
            raise RuntimeError("The WebSocket server did not start in time")
        if self._error is not None:
            raise RuntimeError(f"WebSocket server failed on {self.cfg.host}:{self.cfg.port}: {self._error}")
        self.engine.preview_wanted = lambda: self.preview_wanted

    def stop(self) -> None:
        loop, future = self._loop, self._stop_future
        if loop is not None and future is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(lambda: future.done() or future.set_result(None))
            except RuntimeError:
                pass
        if self._thread is not None:
            self._thread.join(timeout=3)

    def _thread_main(self) -> None:
        try:
            asyncio.run(self._main())
        except BaseException as exc:  # report bind errors to start()
            self._error = exc
            self._ready.set()

    async def _main(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._stop_future = self._loop.create_future()
        unsubscribe = self.bus.subscribe(self._on_bus)
        try:
            async with serve(
                self._handler, self.cfg.host, self.cfg.port, process_request=self._process_request, max_size=2**20
            ) as server:
                sockets = list(getattr(server, "sockets", None) or [])
                if sockets:
                    self.port = sockets[0].getsockname()[1]
                self._ready.set()
                await self._stop_future
        finally:
            unsubscribe()

    # ------------------------------------------------------------ HTTP / handshake
    def _process_request(self, connection: ServerConnection, request: Request) -> Response | None:
        path, _, query = request.path.partition("?")
        if request.headers.get("Upgrade", "").lower() != "websocket":
            if path in ("/", "/index.html"):
                response = connection.respond(HTTPStatus.OK, self._viewer)
                del response.headers["Content-Type"]
                response.headers["Content-Type"] = "text/html; charset=utf-8"
                response.headers["Cache-Control"] = "no-store"
                return response
            if path == "/health":
                return connection.respond(HTTPStatus.OK, "ok\n")
            return connection.respond(HTTPStatus.NOT_FOUND, "Not found\n")
        if path != "/ws":
            return connection.respond(HTTPStatus.NOT_FOUND, "The WebSocket endpoint is /ws\n")
        origin = request.headers.get("Origin")
        if origin is not None and origin not in self.allowed_origins:
            # a web page from any site could otherwise drive this machine
            log.warning("Rejected WebSocket connection from origin %s", origin)
            return connection.respond(HTTPStatus.FORBIDDEN, "Origin not allowed\n")
        if self.token:
            given = parse_qs(query).get("token", [""])[0]
            if not hmac.compare_digest(given, self.token):
                return connection.respond(HTTPStatus.UNAUTHORIZED, "Invalid or missing token\n")
        return None

    # ------------------------------------------------------------ clients
    async def _handler(self, ws: ServerConnection) -> None:
        client = _Client(ws)
        self._clients[ws] = client
        sender = asyncio.create_task(self._sender(client))
        try:
            client.push(_dumps(hello_message(self.engine)))
            async for raw in ws:
                self._on_message(client, raw)
        except ConnectionClosed:
            pass
        finally:
            self._clients.pop(ws, None)
            sender.cancel()

    async def _sender(self, client: _Client) -> None:
        try:
            while True:
                await client.ws.send(await client.queue.get())
        except (ConnectionClosed, asyncio.CancelledError):
            pass

    def _on_message(self, client: _Client, raw: str | bytes) -> None:
        msg_id = None
        try:
            msg = json.loads(raw)
            if not isinstance(msg, dict):
                raise ProtocolError("Messages must be JSON objects")
            msg_id = msg.get("id")
            kind = msg.get("type")
            if kind == "subscribe":
                topics = msg.get("topics")
                if not isinstance(topics, list) or not set(topics) <= set(TOPICS):
                    raise ProtocolError(f"'topics' must be a list among: {', '.join(TOPICS)}")
                client.topics = set(topics)
            elif kind == "get_status":
                client.push(_dumps({"type": "status", "id": msg_id, **self.engine.status()}))
                return
            elif kind == "get_config":
                config = {"type": "config", "id": msg_id, "config": self.engine.cfg.to_dict()}
                config["bindings"] = self.engine.bindings_snapshot()
                client.push(_dumps(config))
                return
            elif kind in ENGINE_COMMANDS:
                self.engine.submit(validate_engine_command(msg, self.engine.cfg))
            else:
                raise ProtocolError(f"Unknown message type {kind!r}")
            client.push(_dumps({"type": "ack", "id": msg_id, "of": kind}))
        except ValueError as exc:  # ProtocolError and JSON errors
            client.push(_dumps({"type": "error", "id": msg_id, "message": str(exc)}))

    # ------------------------------------------------------------ engine -> clients
    def _on_bus(self, topic: str, payload: dict[str, Any]) -> None:
        """Called on the engine thread: serialize, then hand over to the server loop."""
        loop = self._loop
        if loop is None or not self._clients:
            return
        message = _dumps({"type": topic, **payload})
        try:
            loop.call_soon_threadsafe(self._fanout, topic, message)
        except RuntimeError:
            pass  # loop closed during shutdown

    def _fanout(self, topic: str, message: str) -> None:
        for client in list(self._clients.values()):
            if topic in client.topics:
                client.push(message)
