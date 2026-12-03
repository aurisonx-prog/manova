"""TV hub outputs (Android TV Remote v2, LG webOS, Samsung) against fake transports and simulated TVs.

No real TV is involved: the fakes reproduce the protocol messages, and local
servers (TLS + protobuf for Android TV, WebSocket for LG and Samsung) let the
real client code run end to end.
"""

import asyncio
import datetime
import hashlib
import json
import logging
import ssl
import sys
import threading
import time
from pathlib import Path

import pytest

from horizonx.cli import build_parser, load_with_overrides
from horizonx.cli import main as cli_main
from horizonx.config import (
    AndroidTvOutputConfig,
    Config,
    ConfigError,
    LgWebOsOutputConfig,
    SamsungOutputConfig,
    load_config,
    validate,
)
from horizonx.core.types import Command, Intent
from horizonx.outputs import create_sinks
from horizonx.outputs import androidtv
from horizonx.outputs.adb import ADB_KEYCODES
from horizonx.outputs.androidtv import ANDROID_TV_KEYS, AndroidTvSink, RemoteApi, credential_paths, pair
from horizonx.outputs.base import OutputError
from horizonx.outputs.lgwebos import (
    AUDIO_STATUS_URI,
    CLICK_MESSAGE,
    INPUT_SOCKET_URI,
    LG_BUTTONS,
    MEDIA_STATE_URI,
    RETRY_S,
    LgWebOsSink,
    RegistrationError,
    button_message,
    default_key_path,
    move_message,
    mute_state,
    register_message,
    request_message,
    scroll_message,
)
from horizonx.outputs.samsung import SamsungSink

NAVIGATION =(Command.UP, Command.DOWN, Command.LEFT, Command.RIGHT, Command.SELECT, Command.BACK, Command.HOME)


def wait_until(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def self_signed(folder: Path, name: str) -> tuple[Path, Path]:
    """Self-signed certificate and key, like TVs and pairing clients use."""
    x509 = pytest.importorskip("cryptography.x509")
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    cert_path, key_path = folder / f"{name}.pem", folder / f"{name}.key"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    return cert_path, key_path


class ServerThread:
    """An asyncio loop in a background thread, for the simulated TVs."""

    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()

    def run(self, coro, timeout=5.0):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    def stop(self) -> None:
        async def cancel_all():
            tasks = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

        self.run(cancel_all())
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(5)
        self.loop.close()


class LocalWebSocketServer(ServerThread):
    """A real WebSocket server on 127.0.0.1 (LG, Samsung): the sink uses its real client."""

    context: ssl.SSLContext | None = None

    def start(self) -> int:
        from websockets.asyncio.server import serve

        async def open_server():
            return await serve(self._handler, "127.0.0.1", 0, ssl=self.context)

        self.server = self.run(open_server())
        return self.server.sockets[0].getsockname()[1]

    async def _handler(self, ws):
        raise NotImplementedError

    def stop(self) -> None:
        async def close():
            self.server.close()
            await self.server.wait_closed()

        self.run(close())
        super().stop()


# ======================================================================== Android TV


class CannotConnect(Exception):
    pass


class ConnectionClosed(Exception):
    pass


class InvalidAuth(Exception):
    pass


class FakeRemote:
    """Stands in for androidtvremote2.AndroidTVRemote (same constructor and methods)."""

    def __init__(self, client_name, certfile, keyfile, host, api_port=6466, pair_port=6467, loop=None,
                 enable_ime=True, enable_voice=False):
        self.args = (client_name, certfile, keyfile, host)
        self.options = {"api_port": api_port, "pair_port": pair_port, "enable_ime": enable_ime}
        self.loop = loop
        self.connect_errors: list[Exception] = []  # raised by the next async_connect calls
        self.keys: list[str] = []
        self.connected = self.disconnected = self.reconnecting = self.paired = False
        self.connect_threads: list[threading.Thread] = []
        self.available_callbacks = []

    async def async_connect(self):
        assert asyncio.get_running_loop() is self.loop  # used on the loop it was built with
        self.connect_threads.append(threading.current_thread())
        if self.connect_errors:
            raise self.connect_errors.pop(0)
        self.connected = True

    def keep_reconnecting(self, invalid_auth_callback=None):
        self.reconnecting = True

    def add_is_available_updated_callback(self, callback):
        self.available_callbacks.append(callback)

    def disconnect(self):
        self.connected, self.disconnected = False, True

    def send_key_command(self, key_code, direction="SHORT"):
        if not self.connected:
            raise ConnectionClosed("Called send_key_command after disconnect")
        self.keys.append(key_code)

    async def async_generate_cert_if_missing(self):
        cert, key = Path(self.args[1]), Path(self.args[2])
        if cert.exists() and key.exists():
            return False
        cert.write_text("CERT", encoding="utf-8")
        key.write_text("KEY", encoding="utf-8")
        return True

    async def async_get_name_and_mac(self):
        return "Living Room TV", "AA:BB:CC:DD:EE:FF"

    async def async_start_pairing(self):
        pass

    async def async_finish_pairing(self, pairing_code):
        if pairing_code.upper() != "A1B2C3":
            raise InvalidAuth(f"Unexpected hash for pairing code: {pairing_code}")
        self.paired = True


def fake_api(prepare=lambda remote: None):
    created: list[FakeRemote] = []

    def factory(*args, **kwargs):
        remote = FakeRemote(*args, **kwargs)
        prepare(remote)
        created.append(remote)
        return remote

    return RemoteApi(factory, CannotConnect, ConnectionClosed, InvalidAuth), created


@pytest.fixture
def atv_cfg(tmp_path):
    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    cert.write_text("CERT", encoding="utf-8")
    key.write_text("KEY", encoding="utf-8")
    return AndroidTvOutputConfig(host="10.0.0.7", cert_file=str(cert), key_file=str(key))


def test_android_tv_keys_cover_navigation_and_media():
    assert all(c in ANDROID_TV_KEYS for c in NAVIGATION)
    assert set(ANDROID_TV_KEYS) == set(ADB_KEYCODES)  # same commands as the ADB output
    assert ANDROID_TV_KEYS[Command.SELECT] == "KEYCODE_DPAD_CENTER"
    assert ANDROID_TV_KEYS[Command.MUTE] == "KEYCODE_VOLUME_MUTE"


def test_android_tv_key_names_exist_in_the_protocol():
    pb = pytest.importorskip("androidtvremote2.remotemessage_pb2")
    # the protocol reuses the Android key codes, the ones the ADB output sends
    assert {c: pb.RemoteKeyCode.Value(name) for c, name in ANDROID_TV_KEYS.items()} == ADB_KEYCODES


def test_android_tv_sink_sends_keys_from_its_own_event_loop(atv_cfg):
    api, created = fake_api()
    sink = AndroidTvSink(atv_cfg, api=api)
    assert not sink.accepts(Intent.move(0.5, 0.5)) and not sink.accepts(Intent.cmd(Command.CLICK))
    sink.start()
    try:
        assert wait_until(lambda: sink.connected)
        for command in (Command.UP, Command.SELECT, Command.CLICK, Command.VOLUME_UP):
            sink.handle(Intent.cmd(command))
        remote = created[0]
        assert wait_until(lambda: len(remote.keys) == 3)
        assert remote.keys == ["KEYCODE_DPAD_UP", "KEYCODE_DPAD_CENTER", "KEYCODE_VOLUME_UP"]
        assert remote.connect_threads == [sink._thread]  # the worker thread runs the event loop
        assert remote.args == ("HorizonX", atv_cfg.cert_file, atv_cfg.key_file, "10.0.0.7")
        assert remote.options == {"api_port": 6466, "pair_port": 6467, "enable_ime": False}
        assert remote.reconnecting  # after the first connection the library reconnects by itself
    finally:
        sink.close()
    assert remote.disconnected and not sink._thread.is_alive()


def test_android_tv_retries_until_the_tv_answers(atv_cfg, caplog):
    caplog.set_level(logging.INFO, logger="horizonx.outputs.androidtv")
    api, created = fake_api(lambda r: r.connect_errors.extend([CannotConnect("TV off"), ConnectionClosed("booting")]))
    sink = AndroidTvSink(atv_cfg, api=api)
    sink.retry_delays = (0.01,)
    sink.start()
    try:
        assert wait_until(lambda: sink.connected)
        sink.handle(Intent.cmd(Command.HOME))
        assert wait_until(lambda: created[0].keys == ["KEYCODE_HOME"])
        assert len(created[0].connect_threads) == 3
    finally:
        sink.close()
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1 and "Cannot reach Android TV 10.0.0.7" in warnings[0]  # one warning, not one per try


def test_android_tv_hang_ups_suggest_pairing(atv_cfg, caplog):
    caplog.set_level(logging.INFO, logger="horizonx.outputs.androidtv")
    refused = CannotConnect("Couldn't connect to 10.0.0.7:6466")
    refused.__cause__ = ConnectionResetError()  # how a refused certificate can surface on Windows
    api, created = fake_api(lambda r: r.connect_errors.append(refused))
    sink = AndroidTvSink(atv_cfg, api=api)
    sink.retry_delays = (0.01,)
    sink.start()
    try:
        assert wait_until(lambda: sink.connected)
    finally:
        sink.close()
    assert "Android TV 10.0.0.7 hung up" in caplog.text and "horizonx pair androidtv --host 10.0.0.7" in caplog.text


def test_android_tv_drops_commands_while_disconnected(atv_cfg, caplog):
    caplog.set_level(logging.INFO, logger="horizonx.outputs.androidtv")
    api, created = fake_api()
    sink = AndroidTvSink(atv_cfg, api=api)
    sink.start()
    try:
        assert wait_until(lambda: sink.connected)
        remote = created[0]
        remote.connected = False  # the TV went to sleep: the library reports it, then reconnects
        sink._loop.call_soon_threadsafe(remote.available_callbacks[0], False)
        assert wait_until(lambda: not sink.connected)
        sink.handle(Intent.cmd(Command.UP))
        assert wait_until(lambda: "commands are dropped" in caplog.text)
        remote.connected = True
        sink._loop.call_soon_threadsafe(remote.available_callbacks[0], True)
        assert wait_until(lambda: sink.connected)
        sink.handle(Intent.cmd(Command.DOWN))
        assert wait_until(lambda: remote.keys == ["KEYCODE_DPAD_DOWN"])
    finally:
        sink.close()


def test_android_tv_asks_to_pair_when_the_tv_refuses_the_client(atv_cfg, caplog):
    caplog.set_level(logging.INFO, logger="horizonx.outputs.androidtv")
    api, created = fake_api(lambda r: r.connect_errors.append(InvalidAuth("Need to pair")))
    sink = AndroidTvSink(atv_cfg, api=api)
    sink.retry_delays = (0.01,)
    sink.start()
    try:
        assert wait_until(lambda: "horizonx pair androidtv --host 10.0.0.7" in caplog.text)
        time.sleep(0.05)
        assert len(created[0].connect_threads) == 1  # no retry: only pairing can fix it
        assert not sink.connected
    finally:
        sink.close()


def test_android_tv_needs_a_host_a_pairing_and_the_library(tmp_path, monkeypatch):
    api, _ = fake_api()
    with pytest.raises(OutputError, match="host is empty"):
        AndroidTvSink(AndroidTvOutputConfig(), api=api)
    unpaired = AndroidTvOutputConfig(host="10.0.0.7", cert_file=str(tmp_path / "none.pem"), key_file=str(tmp_path / "none.key"))
    with pytest.raises(OutputError, match="horizonx pair androidtv --host 10.0.0.7"):
        AndroidTvSink(unpaired, api=api)
    monkeypatch.setitem(sys.modules, "androidtvremote2", None)  # not installed
    with pytest.raises(OutputError, match=r'pip install "horizonx\[tv\]"'):
        androidtv.load_api()


def test_android_tv_credentials_live_in_the_user_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    cert, key = credential_paths(AndroidTvOutputConfig(host="10.0.0.7"))
    assert (cert, key) == (tmp_path / ".horizonx" / "androidtv-cert.pem", tmp_path / ".horizonx" / "androidtv-key.pem")
    custom = credential_paths(AndroidTvOutputConfig(cert_file="a.pem", key_file="b.pem"))
    assert custom == (Path("a.pem"), Path("b.pem"))


def test_android_tv_pairing_creates_the_certificate_and_retries_a_wrong_code(tmp_path):
    folder = tmp_path / "identity"  # created by the pairing
    cfg = AndroidTvOutputConfig(host="10.0.0.7", cert_file=str(folder / "cert.pem"), key_file=str(folder / "key.pem"))
    api, created = fake_api()
    codes, said = iter(["123", "a1 b2 c3"]), []
    pair(cfg, read_code=lambda prompt: next(codes), say=said.append, api=api)
    remote = created[0]
    assert remote.paired and remote.disconnected
    assert (folder / "cert.pem").read_text(encoding="utf-8") == "CERT"
    assert any("Living Room TV" in line for line in said)
    assert any("Wrong code" in line for line in said)
    assert remote.connect_threads  # the pairing was checked with a real connection


def test_android_tv_pairing_can_be_cancelled(tmp_path):
    cfg = AndroidTvOutputConfig(host="10.0.0.7", cert_file=str(tmp_path / "cert.pem"), key_file=str(tmp_path / "key.pem"))
    api, created = fake_api()
    with pytest.raises(OutputError, match="cancelled"):
        pair(cfg, read_code=lambda prompt: "", say=lambda line: None, api=api)

    def closed_stdin(prompt):
        raise EOFError

    with pytest.raises(OutputError, match="cancelled"):
        pair(cfg, read_code=closed_stdin, say=lambda line: None, api=api)
    with pytest.raises(OutputError, match="Pairing failed"):
        pair(cfg, read_code=lambda prompt: "000000", say=lambda line: None, api=api)
    assert all(r.disconnected and not r.paired for r in created)


class SimulatedAndroidTv(ServerThread):
    """Server side of the Android TV Remote protocol v2, enough to accept a client and record keys."""

    def __init__(self, cert: Path, key: Path, trusted: Path) -> None:
        super().__init__()
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.load_cert_chain(cert, key)
        self.context.verify_mode = ssl.CERT_REQUIRED
        self.context.load_verify_locations(cafile=str(trusted))  # paired = the TV trusts this certificate
        self.keys: list[int] = []

    def start(self) -> int:
        self.server = self.run(asyncio.start_server(self._client, "127.0.0.1", 0, ssl=self.context))
        return self.server.sockets[0].getsockname()[1]

    def stop(self) -> None:
        self.loop.call_soon_threadsafe(self.server.close)
        super().stop()

    async def _client(self, reader, writer):
        from androidtvremote2.remotemessage_pb2 import RemoteMessage

        def send(msg):
            data = msg.SerializeToString()
            writer.write(varint(len(data)) + data)

        try:
            hello = RemoteMessage()
            hello.remote_configure.code1 = 611  # ping, keys, power, volume, app links
            hello.remote_configure.device_info.model = "Simulated TV"
            send(hello)
            await read_message(reader, RemoteMessage)  # the client's configuration
            active = RemoteMessage()
            active.remote_set_active.SetInParent()
            send(active)
            await read_message(reader, RemoteMessage)
            started = RemoteMessage()
            started.remote_start.started = True
            send(started)
            while True:
                msg = await read_message(reader, RemoteMessage)
                if msg.HasField("remote_key_inject"):
                    self.keys.append(msg.remote_key_inject.key_code)
        except (asyncio.IncompleteReadError, ConnectionError, ssl.SSLError):
            pass
        finally:
            writer.close()


def varint(value: int) -> bytes:
    out = bytearray()
    while value > 0x7F:
        out.append(value & 0x7F | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


async def read_message(reader, message_type):
    """One varint-length-prefixed protobuf message, as both Android TV ports frame them."""
    length, shift = 0, 0
    while True:
        byte = (await reader.readexactly(1))[0]
        length |= (byte & 0x7F) << shift
        if byte < 0x80:
            break
        shift += 7
    msg = message_type()
    msg.ParseFromString(await reader.readexactly(length))
    return msg


def pairing_hash(client_cert, server_cert, code_tail: str) -> bytes:
    """What both sides derive from the two certificates and the code shown on the TV."""
    digest = hashlib.sha256()
    for cert in (client_cert, server_cert):
        numbers = cert.public_key().public_numbers()
        digest.update(bytes.fromhex(f"{numbers.n:X}"))
        digest.update(bytes.fromhex(f"0{numbers.e:X}"))
    digest.update(bytes.fromhex(code_tail))
    return digest.digest()


class SimulatedAndroidTvPairing(ServerThread):
    """Pairing port of an Android TV (the "polo" protocol): shows a code, accepts the matching secret."""

    def __init__(self, cert: Path, key: Path, trusted: Path) -> None:
        super().__init__()
        self.cert = cert
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.load_cert_chain(cert, key)
        self.context.verify_mode = ssl.CERT_REQUIRED  # a real TV accepts any client here
        self.context.load_verify_locations(cafile=str(trusted))
        self.code = ""  # shown on the TV screen
        self.paired = False

    def start(self) -> int:
        self.server = self.run(asyncio.start_server(self._client, "127.0.0.1", 0, ssl=self.context))
        return self.server.sockets[0].getsockname()[1]

    def stop(self) -> None:
        self.loop.call_soon_threadsafe(self.server.close)
        super().stop()

    async def _client(self, reader, writer):
        from androidtvremote2.polo_pb2 import Options, OuterMessage
        from cryptography import x509

        def send(fill):
            msg = OuterMessage()
            msg.protocol_version = 2
            msg.status = OuterMessage.Status.STATUS_OK
            fill(msg)
            data = msg.SerializeToString()
            writer.write(varint(len(data)) + data)

        def options(msg):
            msg.options.preferred_role = Options.RoleType.ROLE_TYPE_INPUT
            encoding = msg.options.input_encodings.add()
            encoding.type = Options.Encoding.ENCODING_TYPE_HEXADECIMAL
            encoding.symbol_length = 6

        try:
            await read_message(reader, OuterMessage)  # pairing request
            send(lambda msg: setattr(msg.pairing_request_ack, "server_name", "Simulated TV"))
            await read_message(reader, OuterMessage)  # the client's options
            send(options)
            await read_message(reader, OuterMessage)  # configuration
            client = x509.load_der_x509_certificate(writer.get_extra_info("ssl_object").getpeercert(True))
            server = x509.load_pem_x509_certificate(self.cert.read_bytes())
            digest = pairing_hash(client, server, "C3D4")
            self.code = f"{digest[0]:02X}C3D4"
            send(lambda msg: msg.configuration_ack.SetInParent())
            secret = await read_message(reader, OuterMessage)
            if secret.secret.secret == digest:
                self.paired = True
                send(lambda msg: setattr(msg.secret_ack, "secret", digest))
        except (asyncio.IncompleteReadError, ConnectionError, ssl.SSLError):
            pass
        finally:
            writer.close()


def test_android_tv_sink_drives_a_simulated_tv_with_the_real_library(tmp_path):
    pytest.importorskip("androidtvremote2")
    client_cert, client_key = self_signed(tmp_path, "client")
    tv = SimulatedAndroidTv(*self_signed(tmp_path, "tv"), trusted=client_cert)
    port = tv.start()
    cfg = AndroidTvOutputConfig(host="127.0.0.1", api_port=port, cert_file=str(client_cert), key_file=str(client_key))
    sink = AndroidTvSink(cfg)
    sink.start()
    try:
        assert wait_until(lambda: sink.connected, 10)
        for command in (Command.UP, Command.SELECT, Command.CLICK, Command.MUTE):
            sink.handle(Intent.cmd(command))
        assert wait_until(lambda: len(tv.keys) == 3, 10)
    finally:
        sink.close()
        tv.stop()
    assert tv.keys == [19, 23, 164]


@pytest.mark.parametrize("tls", ["1.2", "1.3"])
def test_android_tv_sink_asks_to_pair_when_a_real_tv_refuses_the_certificate(tmp_path, caplog, tls):
    pytest.importorskip("androidtvremote2")
    caplog.set_level(logging.INFO, logger="horizonx.outputs.androidtv")
    client_cert, client_key = self_signed(tmp_path, "client")
    stranger, _ = self_signed(tmp_path, "stranger")
    tv = SimulatedAndroidTv(*self_signed(tmp_path, "tv"), trusted=stranger)
    if tls == "1.2":  # the refusal ends the handshake; with 1.3 the TV hangs up just after it
        tv.context.maximum_version = ssl.TLSVersion.TLSv1_2
    port = tv.start()
    cfg = AndroidTvOutputConfig(host="127.0.0.1", api_port=port, cert_file=str(client_cert), key_file=str(client_key))
    sink = AndroidTvSink(cfg)
    sink.retry_delays = (0.05,)
    sink.start()
    try:
        assert wait_until(lambda: "horizonx pair androidtv --host 127.0.0.1" in caplog.text, 10)
        assert not sink.connected
    finally:
        sink.close()
        tv.stop()


def test_pair_command_pairs_a_simulated_android_tv(tmp_path, monkeypatch, capsys):
    pytest.importorskip("androidtvremote2")
    from androidtvremote2.certificate_generator import generate_selfsigned_cert

    def identity(name, common_name):  # RSA, like real TVs: the pairing hash uses RSA numbers
        cert, key = tmp_path / f"{name}.pem", tmp_path / f"{name}.key"
        for path, pem in zip((cert, key), generate_selfsigned_cert(common_name)):
            path.write_bytes(pem)
        return cert, key

    client_cert, client_key = identity("client", "HorizonX")
    tv_cert, tv_key = identity("tv", "atvremote/sim/sim/Simulated TV/AA:BB:CC:DD:EE:FF")
    pairing = SimulatedAndroidTvPairing(tv_cert, tv_key, trusted=client_cert)
    remote = SimulatedAndroidTv(tv_cert, tv_key, trusted=client_cert)
    try:
        pair_port, api_port = pairing.start(), remote.start()
        settings = tmp_path / "tv.toml"
        settings.write_text(
            f'[outputs.androidtv]\nhost = "127.0.0.1"\napi_port = {api_port}\npair_port = {pair_port}\n'
            f"cert_file = {json.dumps(str(client_cert))}\nkey_file = {json.dumps(str(client_key))}\n",
            encoding="utf-8",
        )

        class UserTypingTheCode:
            def readline(self):
                return pairing.code + "\n"

        monkeypatch.setattr(sys, "stdin", UserTypingTheCode())
        assert cli_main(["pair", "androidtv", "-c", str(settings)]) == 0
    finally:
        pairing.stop()
        remote.stop()
    out = capsys.readouterr().out
    assert pairing.paired and '"Simulated TV" now shows a 6-character code.' in out
    assert "Paired with 127.0.0.1." in out and "did not answer" not in out  # control port checked too


# ======================================================================== LG webOS


class FakeLgTv:
    """Simulated LG webOS TV: SSAP answers, plus a record of requests and pointer messages."""

    def __init__(self, key: str = "KEY-1", accept: bool = True) -> None:
        self.key = key
        self.accept = accept  # what the user answers to the prompt on the TV
        self.socket_path = "wss://10.0.0.8:3001/resources/abc/netinput.pointer.sock"
        self.registrations: list[dict] = []
        self.requests: list[tuple[str, dict]] = []
        self.pointer: list[str] = []
        self.mute: bool | None = False  # None: the TV does not report it
        self.play_state: str | None = "playing"  # None: the TV cannot report it
        self.refused: tuple[str, ...] = ()  # URL prefixes that cannot be opened
        self.sockets: list[FakeSocket] = []

    @property
    def uris(self) -> list[str]:
        return [uri for uri, _ in self.requests]

    def open(self, url: str, timeout: float) -> "FakeSocket":
        if url.startswith(self.refused):
            raise ConnectionRefusedError(url)
        sock = FakeSocket(self, url)
        self.sockets.append(sock)
        return sock

    def respond(self, text: str) -> list[str]:
        msg = json.loads(text)

        def reply(**fields):
            return json.dumps({"id": msg.get("id"), **fields})

        if msg["type"] == "hello":
            return [reply(type="hello", payload={"protocolVersion": 1})]
        if msg["type"] == "register":
            self.registrations.append(msg["payload"])
            if msg["payload"].get("client-key") == self.key:
                return [reply(type="registered", payload={"client-key": self.key})]
            if self.accept:
                answer = reply(type="registered", payload={"client-key": self.key})
            else:
                answer = reply(type="error", error="403 User denied access", payload={})
            return [reply(type="response", payload={"pairingType": "PROMPT", "returnValue": True}), answer]
        uri = msg["uri"].removeprefix("ssap://")
        self.requests.append((uri, msg.get("payload") or {}))
        payload = self.answer(uri, msg.get("payload") or {})
        if payload is None:
            return [reply(type="error", error="404 no such service or method", payload={})]
        return [reply(type="response", payload={"returnValue": True, **payload})]

    def answer(self, uri: str, payload: dict):
        if uri == "system/getSystemInfo":
            return {"modelName": "OLED55C1"}
        if uri == INPUT_SOCKET_URI:
            return {"socketPath": self.socket_path}
        if uri == AUDIO_STATUS_URI:
            return {"volume": 12} if self.mute is None else {"volume": 12, "mute": self.mute}
        if uri == "audio/setMute":
            self.mute = payload["mute"]
            return {}
        if uri == MEDIA_STATE_URI:
            if self.play_state is None:
                return None
            return {"foregroundAppInfo": [{"appId": "youtube.leanback.v4", "playState": self.play_state}]}
        return {}


class FakeSocket:
    """One WebSocket to the FakeLgTv, with the interface of the websockets sync client."""

    def __init__(self, tv: FakeLgTv, url: str) -> None:
        self.tv, self.url = tv, url
        self.sent: list[str] = []
        self.inbox: list[str] = []
        self.closed = False

    def send(self, text: str) -> None:
        if self.closed:
            raise ConnectionError("socket closed by the TV")
        self.sent.append(text)
        if "netinput" in self.url:
            self.tv.pointer.append(text)
        else:
            self.inbox.extend(self.tv.respond(text))

    def recv(self, timeout: float | None = None) -> str:
        if self.closed:
            raise ConnectionError("socket closed by the TV")
        if not self.inbox:
            raise TimeoutError
        return self.inbox.pop(0)

    def close(self) -> None:
        self.closed = True


def lg_sink(tmp_path, tv, **options) -> LgWebOsSink:
    cfg = LgWebOsOutputConfig(host="10.0.0.8", key_file=str(tmp_path / "lg.key"), **options)
    return LgWebOsSink(cfg, open_socket=tv.open)


def test_lg_message_formats():
    assert button_message("UP") == "type:button\nname:UP\n\n"
    assert move_message(12, -3, drag=True) == "type:move\ndx:12\ndy:-3\ndown:1\n\n"
    assert scroll_message(0, 2) == "type:scroll\ndx:0\ndy:2\n\n"
    assert CLICK_MESSAGE == "type:click\n\n"
    assert json.loads(request_message(7, "audio/volumeUp")) == {
        "id": 7, "type": "request", "uri": "ssap://audio/volumeUp", "payload": {},
    }
    registration = json.loads(register_message("abc"))
    assert registration["type"] == "register" and registration["payload"]["client-key"] == "abc"
    assert registration["payload"]["pairingType"] == "PROMPT"
    assert "CONTROL_MOUSE_AND_KEYBOARD" in registration["payload"]["manifest"]["permissions"]
    assert "client-key" not in json.loads(register_message())["payload"]
    assert all(c in LG_BUTTONS for c in NAVIGATION) and LG_BUTTONS[Command.SELECT] == "ENTER"
    assert mute_state({"mute": True}) is True
    assert mute_state({"volumeStatus": {"muteStatus": False}}) is False
    assert mute_state({"volume": 3}) is None and mute_state(None) is None


def test_lg_key_file_and_urls():
    assert default_key_path("10.0.0.8").name == "lgwebos-10.0.0.8.key"
    assert default_key_path("fe80::1").name == "lgwebos-fe80__1.key"  # valid on Windows too
    sink = LgWebOsSink(LgWebOsOutputConfig(host="fe80::1"), open_socket=FakeLgTv().open)
    assert sink.urls == ["wss://[fe80::1]:3001", "ws://[fe80::1]:3000"]
    with pytest.raises(OutputError, match="host is empty"):
        LgWebOsSink(LgWebOsOutputConfig())
    cfg = Config()
    cfg.outputs.lgwebos.pointer_speed = 0
    with pytest.raises(ConfigError, match="pointer_speed"):
        validate(cfg)


def test_lg_first_connection_prompts_then_the_saved_key_is_reused(tmp_path):
    tv = FakeLgTv()
    sink = lg_sink(tmp_path, tv)
    sink.connect()
    main = tv.sockets[0]
    assert [json.loads(m)["type"] for m in main.sent] == ["hello", "request", "register", "request"]
    assert "client-key" not in tv.registrations[0]
    assert (tmp_path / "lg.key").read_text(encoding="utf-8") == "KEY-1"
    assert sink.model == "OLED55C1" and sink.connected
    assert tv.sockets[1].url == tv.socket_path
    sink.disconnect()
    assert main.closed and not sink.connected
    sink.connect()
    assert tv.registrations[1]["client-key"] == "KEY-1"
    sink.pair()  # pairing again always asks the TV
    assert "client-key" not in tv.registrations[2]
    assert not sink.connected


def test_lg_falls_back_to_the_plain_port_and_remembers_it(tmp_path):
    tv = FakeLgTv()
    tv.refused = ("wss://",)
    tv.socket_path = "ws://10.0.0.8:3000/resources/abc/netinput.pointer.sock"
    sink = lg_sink(tmp_path, tv)
    sink.connect()
    assert tv.sockets[0].url == "ws://10.0.0.8:3000"
    assert sink.urls[0] == "ws://10.0.0.8:3000"


def test_lg_pointer_socket_moves_to_the_tls_port_when_needed(tmp_path):
    tv = FakeLgTv()
    tv.refused = ("ws://",)  # recent firmware: only the TLS port is open
    tv.socket_path = "ws://10.0.0.8:3000/resources/abc/netinput.pointer.sock"
    sink = lg_sink(tmp_path, tv)
    sink.connect()
    assert tv.sockets[-1].url == "wss://10.0.0.8:3001/resources/abc/netinput.pointer.sock"


def test_lg_keys_use_the_pointer_socket_and_volume_uses_ssap(tmp_path):
    tv = FakeLgTv()
    sink = lg_sink(tmp_path, tv)
    sink.connect()
    tv.requests.clear()
    commands = (Command.UP, Command.SELECT, Command.BACK, Command.VOLUME_UP, Command.PREVIOUS_TRACK, Command.MUTE, Command.MUTE)
    sink.send_batch([Intent.cmd(c) for c in commands])
    assert tv.pointer == [button_message(name) for name in ("UP", "ENTER", "BACK")]
    assert tv.uris == ["audio/volumeUp", "media.controls/rewind", AUDIO_STATUS_URI, "audio/setMute", AUDIO_STATUS_URI, "audio/setMute"]
    assert [p for uri, p in tv.requests if uri == "audio/setMute"] == [{"mute": True}, {"mute": False}]
    tv.mute = None  # this firmware does not report the mute state: use the remote's toggle key
    sink.send_batch([Intent.cmd(Command.MUTE)])
    assert tv.pointer[-1] == button_message("MUTE")


def test_lg_play_pause_follows_the_tv_or_alternates(tmp_path):
    tv = FakeLgTv()
    sink = lg_sink(tmp_path, tv)
    sink.connect()
    tv.requests.clear()
    sink.send_batch([Intent.cmd(Command.PLAY_PAUSE)])  # playing -> pause
    tv.play_state = "paused"
    sink.send_batch([Intent.cmd(Command.PLAY_PAUSE)])  # paused -> play
    tv.play_state = None  # older firmware: no media state
    sink.send_batch([Intent.cmd(Command.PLAY_PAUSE), Intent.cmd(Command.PLAY_PAUSE)])
    assert tv.uris == [
        MEDIA_STATE_URI, "media.controls/pause",
        MEDIA_STATE_URI, "media.controls/play",
        MEDIA_STATE_URI, "media.controls/pause",  # asked once, then alternates
        "media.controls/play",
    ]


def test_lg_pointer_moves_are_relative_and_pinches_click_or_drag(tmp_path):
    tv = FakeLgTv()
    sink = lg_sink(tmp_path, tv)
    sink.connect()
    now = [100.0]
    sink.clock = lambda: now[0]
    sink.send_batch([Intent.move(0.5, 0.5)])  # first point: the cursor stays where it is
    assert tv.pointer == []
    now[0] += 0.03
    sink.send_batch([Intent.move(0.625, 0.5), Intent.move(0.75, 0.375)])  # one message per batch
    assert tv.pointer == [move_message(480, -135)]
    sink.send_batch([Intent.down(), Intent.up()])  # pinch without travel
    assert tv.pointer[-1] == CLICK_MESSAGE
    sink.send_batch([Intent.down()])
    now[0] += 0.03
    sink.send_batch([Intent.move(0.875, 0.375)])
    sink.send_batch([Intent.up()])
    assert tv.pointer[-2:] == [move_message(240, 0, drag=True), move_message(0, 0)]
    now[0] += 2  # hand back after a pause: a new stroke, no jump
    sink.send_batch([Intent.move(0.125, 0.875)])
    now[0] += 0.03
    sink.send_batch([Intent.move(0.25, 0.875)])
    assert tv.pointer[-1] == move_message(240, 0)
    sink.send_batch([Intent.scroll(0, 2), Intent.cmd(Command.DOUBLE_CLICK)])
    assert tv.pointer[-3:] == [scroll_message(0, -2), CLICK_MESSAGE, CLICK_MESSAGE]


def test_lg_pointer_speed_and_disabling_the_pointer(tmp_path):
    tv = FakeLgTv()
    sink = lg_sink(tmp_path, tv, pointer_speed=2.0)
    sink.connect()
    sink.send_batch([Intent.move(0.5, 0.5), Intent.move(0.625, 0.5)])
    assert tv.pointer == [move_message(480, 0)]
    plain = lg_sink(tmp_path, tv, pointer=False)
    assert not plain.accepts(Intent.move(0.5, 0.5)) and not plain.accepts(Intent.cmd(Command.CLICK))
    assert plain.accepts(Intent.cmd(Command.UP)) and plain.accepts(Intent.cmd(Command.PLAY_PAUSE))


def test_lg_reconnects_once_when_the_tv_closed_the_sockets(tmp_path):
    tv = FakeLgTv()
    sink = lg_sink(tmp_path, tv)
    sink.connect()
    for sock in tv.sockets:
        sock.close()  # TV restarted
    sink.send_batch([Intent.cmd(Command.UP)])
    assert tv.pointer == [button_message("UP")]
    assert len([s for s in tv.sockets if "netinput" not in s.url]) == 2


def test_lg_unreachable_tv_is_retried_later(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="horizonx.outputs.lgwebos")
    tv = FakeLgTv()
    tv.refused = ("wss://", "ws://")
    sink = lg_sink(tmp_path, tv)
    now = [0.0]
    sink.clock = lambda: now[0]
    sink.on_start()
    assert "Cannot reach LG TV 10.0.0.8" in caplog.text
    tv.refused = ()
    sink.send_batch([Intent.cmd(Command.UP)])  # too early: dropped without a new attempt
    assert tv.sockets == []
    now[0] = RETRY_S + 1
    sink.send_batch([Intent.cmd(Command.DOWN)])
    assert tv.pointer == [button_message("DOWN")]


def test_lg_declined_prompt_stops_the_attempts(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="horizonx.outputs.lgwebos")
    tv = FakeLgTv(accept=False)
    sink = lg_sink(tmp_path, tv)
    sink.on_start()
    assert "horizonx pair lgwebos --host 10.0.0.8" in caplog.text
    opened = len(tv.sockets)
    sink.send_batch([Intent.cmd(Command.UP)])
    assert len(tv.sockets) == opened and tv.pointer == []  # no new prompt on the TV
    assert not (tmp_path / "lg.key").exists()
    with pytest.raises(RegistrationError, match="refused"):
        sink.pair()


def test_lg_worker_thread_reuses_the_saved_key(tmp_path):
    tv = FakeLgTv()
    (tmp_path / "lg.key").write_text("KEY-1", encoding="utf-8")
    sink = lg_sink(tmp_path, tv)
    sink.start()
    try:
        sink.handle(Intent.cmd(Command.HOME))
        assert wait_until(lambda: tv.pointer == [button_message("HOME")])
    finally:
        sink.close()
    assert tv.registrations[0]["client-key"] == "KEY-1"  # no prompt
    assert all(s.closed for s in tv.sockets)


class LocalWebOsServer(LocalWebSocketServer):
    """FakeLgTv behind a real WebSocket server: the sink uses its real client."""

    def __init__(self, tv: FakeLgTv, context: ssl.SSLContext | None = None) -> None:
        super().__init__()
        self.tv, self.context = tv, context

    async def _handler(self, ws):
        pointer = "netinput" in ws.request.path
        async for raw in ws:
            if pointer:
                self.tv.pointer.append(raw)
            else:
                for reply in self.tv.respond(raw):
                    await ws.send(reply)


@pytest.mark.parametrize("secure", [False, True], ids=["ws", "wss"])
def test_lg_sink_talks_to_a_local_websocket_server(tmp_path, secure):
    context = None
    if secure:
        cert, key = self_signed(tmp_path, "lgtv")
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
    tv = FakeLgTv()
    server = LocalWebOsServer(tv, context)
    port = server.start()
    scheme = "wss" if secure else "ws"
    tv.socket_path = f"{scheme}://127.0.0.1:{port}/resources/abc/netinput.pointer.sock"
    sink = LgWebOsSink(LgWebOsOutputConfig(host="127.0.0.1", key_file=str(tmp_path / "lg.key")))
    sink.urls = [f"{scheme}://127.0.0.1:{port}"]
    sink.start()
    try:
        for command in (Command.UP, Command.VOLUME_DOWN, Command.MUTE):
            sink.handle(Intent.cmd(command))
        assert wait_until(lambda: tv.pointer == [button_message("UP")] and tv.uris[-1:] == ["audio/setMute"], 10)
    finally:
        sink.close()
        server.stop()
    assert tv.uris[-3:] == ["audio/volumeDown", AUDIO_STATUS_URI, "audio/setMute"]
    assert (tmp_path / "lg.key").read_text(encoding="utf-8") == "KEY-1"


# ======================================================================== Samsung


class LocalSamsungServer(LocalWebSocketServer):
    """The remote-control channel of a Samsung TV: grants a token, then records the keys."""

    def __init__(self) -> None:
        super().__init__()
        self.keys: list[str] = []

    async def _handler(self, ws):
        await ws.send(json.dumps({"event": "ms.channel.connect", "data": {"token": "T1"}}))
        async for raw in ws:
            msg = json.loads(raw)
            if msg.get("method") == "ms.remote.control":
                self.keys.append(msg["params"]["DataOfCmd"])


def test_samsung_sink_talks_to_a_local_websocket_server(tmp_path, monkeypatch, recwarn):
    for name in ("no_proxy", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ws_proxy", "http://127.0.0.1:1")  # a system proxy must not carry the LAN connection to the TV
    server = LocalSamsungServer()
    port = server.start()
    token_file = tmp_path / "samsung.token"
    sink = SamsungSink(SamsungOutputConfig(host="127.0.0.1", port=port, secure=False, token_file=str(token_file)))
    sink.start()
    try:
        for command in (Command.UP, Command.SELECT):
            sink.handle(Intent.cmd(command))
        assert wait_until(lambda: server.keys == ["KEY_UP", "KEY_ENTER"])
    finally:
        sink.close()
        server.stop()
    assert token_file.read_text(encoding="utf-8") == "T1"
    # websockets >= 17 warns about connections kept open outside a `with` block
    assert [str(w.message) for w in recwarn if issubclass(w.category, DeprecationWarning)] == []


def test_samsung_sink_works_with_websockets_13_and_14(tmp_path, monkeypatch):
    options, sent = [], []

    class Connection:  # the ClientConnection that connect() returns
        def recv(self, timeout=None):
            return json.dumps({"event": "ms.channel.connect", "data": {"token": "T1"}})

        def send(self, message):
            sent.append(json.loads(message)["params"]["DataOfCmd"])

    def connect(uri, *, ssl=None, open_timeout=10, **kwargs):  # no proxy or legacy option yet
        options.append(kwargs)  # unknown options would reach socket.create_connection and fail
        return Connection()

    monkeypatch.setattr("websockets.sync.client.connect", connect)
    sink = SamsungSink(SamsungOutputConfig(host="10.0.0.9", token_file=str(tmp_path / "samsung.token")))
    sink.on_start()
    sink.send(Intent.cmd(Command.UP))
    assert options == [{}] and sent == ["KEY_UP"]


# ======================================================================== command line


def test_tv_outputs_are_selectable_from_the_command_line(tmp_path, monkeypatch, atv_cfg):
    path = tmp_path / "tv.toml"
    path.write_text(
        f'[outputs.androidtv]\nhost = "10.0.0.7"\ncert_file = {json.dumps(atv_cfg.cert_file)}\n'
        f'key_file = {json.dumps(atv_cfg.key_file)}\n\n[outputs.lgwebos]\nhost = "10.0.0.8"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(androidtv, "load_api", lambda: fake_api()[0])
    args = build_parser().parse_args(["run", "--mode", "tv", "--output", "androidtv,lgwebos", "-c", str(path)])
    cfg, _ = load_with_overrides(args)
    sinks = create_sinks(cfg.outputs)  # built, not started: nothing is contacted
    assert cfg.mode == "tv" and [s.name for s in sinks] == ["androidtv", "lgwebos"]


def test_pair_command_remembers_the_tv(tmp_path, monkeypatch, capsys):
    user_file = tmp_path / "user.toml"
    for module in ("horizonx.config", "horizonx.cli"):
        monkeypatch.setattr(f"{module}.user_config_path", lambda: user_file)
    paired = []
    monkeypatch.setattr(androidtv, "pair", lambda cfg: paired.append(("androidtv", cfg.host)))
    monkeypatch.setattr(LgWebOsSink, "pair", lambda self: paired.append(("lgwebos", self.cfg.host)))
    assert cli_main(["pair", "androidtv"]) == 2  # no address yet
    assert "--host IP" in capsys.readouterr().err
    assert cli_main(["pair", "androidtv", "--host", "10.0.0.7"]) == 0
    assert cli_main(["pair", "lgwebos", "--host", "10.0.0.8"]) == 0
    assert cli_main(["pair", "androidtv"]) == 0  # the saved address is reused
    assert paired == [("androidtv", "10.0.0.7"), ("lgwebos", "10.0.0.8"), ("androidtv", "10.0.0.7")]
    saved = load_config(user_file).outputs
    assert (saved.androidtv.host, saved.lgwebos.host) == ("10.0.0.7", "10.0.0.8")
    assert "horizonx run --mode tv --output androidtv" in capsys.readouterr().out
    explicit = tmp_path / "mine.toml"
    explicit.write_text("# my comments\n", encoding="utf-8")
    assert cli_main(["pair", "lgwebos", "--host", "10.0.0.9", "-c", str(explicit)]) == 0
    assert explicit.read_text(encoding="utf-8") == "# my comments\n"  # never rewritten
    assert 'host = "10.0.0.9"' in capsys.readouterr().out
