"""WebSocket API: the contract the UI app relies on (see docs/PROTOCOL.md)."""

import json
import urllib.request

import pytest
from horizonx.simulation import timeline
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect

from horizonx.config import Config
from horizonx.engine import Engine
from horizonx.outputs import LogSink, Router
from horizonx.server.ws_server import WsServer


def start_server(token=""):
    cfg = Config()
    cfg.server.port = 0  # any free port
    cfg.server.token = token
    engine = Engine(cfg, Router([LogSink()]))
    server = WsServer(cfg.server, engine, engine.bus)
    server.start()
    return server


@pytest.fixture
def server():
    srv = start_server()
    yield srv
    srv.stop()


def receive(ws, kind, limit=100):
    for _ in range(limit):
        msg = json.loads(ws.recv(timeout=5))
        if msg["type"] == kind:
            return msg
    raise AssertionError(f"no '{kind}' message received")


def test_viewer_page_is_served(server):
    with urllib.request.urlopen(f"http://127.0.0.1:{server.port}/", timeout=5) as response:
        assert response.status == 200
        assert response.headers["Content-Type"].startswith("text/html")
        assert "HorizonX" in response.read().decode("utf-8")


def test_hello_then_command_ack_then_status(server):
    with connect(f"ws://127.0.0.1:{server.port}/ws") as ws:
        hello = receive(ws, "hello")
        assert hello["protocol"] == 1 and "tv" in hello["modes"] and "pinch" in hello["poses"]
        ws.send(json.dumps({"id": 7, "type": "set_mode", "mode": "tv"}))
        assert receive(ws, "ack")["id"] == 7
        server.engine.step(timeline([(None, 0.04)])[0])  # the engine applies queued commands each frame
        assert server.engine.mode.name == "tv"
        assert receive(ws, "status")["mode"] == "tv"


def test_frames_stream_landmarks(server):
    with connect(f"ws://127.0.0.1:{server.port}/ws") as ws:
        receive(ws, "hello")
        server.engine.step(timeline([("open_palm", 0.04)])[0])
        frame = receive(ws, "frame")
        assert len(frame["hand"]["landmarks"]) == 21 and frame["size"] == [640, 480]


def test_invalid_messages_get_an_error(server):
    with connect(f"ws://127.0.0.1:{server.port}/ws") as ws:
        receive(ws, "hello")
        ws.send(json.dumps({"id": 1, "type": "set_mode", "mode": "spaceship"}))
        error = receive(ws, "error")
        assert error["id"] == 1 and "spaceship" in error["message"]
        ws.send("not json")
        assert receive(ws, "error")


def test_web_pages_from_other_sites_cannot_connect(server):
    with pytest.raises(InvalidStatus) as excinfo:
        connect(f"ws://127.0.0.1:{server.port}/ws", origin="http://evil.example")
    assert excinfo.value.response.status_code == 403


def test_token_is_enforced_when_configured():
    server = start_server(token="s3cret")
    try:
        with pytest.raises(InvalidStatus):
            connect(f"ws://127.0.0.1:{server.port}/ws")
        with connect(f"ws://127.0.0.1:{server.port}/ws?token=s3cret") as ws:
            assert receive(ws, "hello")
    finally:
        server.stop()
