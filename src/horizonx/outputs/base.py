"""Output sinks execute intents on a device; the Router fans intents out to them."""

from __future__ import annotations

import logging
import queue
import threading
from abc import ABC, abstractmethod
from collections.abc import Iterable

from horizonx.core.types import Command, Intent, IntentKind

log = logging.getLogger(__name__)


class OutputError(RuntimeError):
    """An output cannot be created or cannot reach its device."""


class Sink(ABC):
    name = "sink"
    supports_pointer = False
    commands: frozenset[Command] = frozenset()

    def start(self) -> None:
        """Called once before the first intent."""

    def accepts(self, intent: Intent) -> bool:
        if intent.kind is IntentKind.COMMAND:
            return intent.command in self.commands
        return self.supports_pointer

    @abstractmethod
    def handle(self, intent: Intent) -> None: ...

    def close(self) -> None:
        """Release held buttons, connections and processes."""


class ThreadedSink(Sink):
    """Base for sinks with slow I/O (network, subprocess).

    Intents are queued and sent from a worker thread, in batches, so the
    vision loop never waits for a TV or a socket.
    """

    def __init__(self, max_queue: int = 64) -> None:
        self._queue: queue.Queue[Intent] = queue.Queue(maxsize=max_queue)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name=f"sink-{self.name}", daemon=True)
        self._thread.start()

    def handle(self, intent: Intent) -> None:
        try:
            self._queue.put_nowait(intent)
        except queue.Full:
            log.warning("%s output is not keeping up, dropping %s", self.name, intent.command or intent.kind)

    def on_start(self) -> None:
        """Runs on the worker thread before the first intent (connect, pair...)."""

    def _run(self) -> None:
        try:
            self.on_start()
        except Exception:
            log.exception("%s output failed to start", self.name)
        while not self._stop.is_set():
            try:
                batch = [self._queue.get(timeout=0.2)]
            except queue.Empty:
                continue
            while True:
                try:
                    batch.append(self._queue.get_nowait())
                except queue.Empty:
                    break
            try:
                self.send_batch(batch)
            except Exception:
                log.exception("%s output failed to send %d intent(s)", self.name, len(batch))

    def send_batch(self, intents: list[Intent]) -> None:
        for intent in intents:
            self.send(intent)

    @abstractmethod
    def send(self, intent: Intent) -> None: ...

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)


class Router:
    def __init__(self, sinks: Iterable[Sink]) -> None:
        self.sinks = list(sinks)
        self._unsupported_logged: set[str] = set()

    @property
    def names(self) -> list[str]:
        return [s.name for s in self.sinks]

    def start(self) -> None:
        for sink in self.sinks:
            sink.start()

    def dispatch(self, intents: Iterable[Intent]) -> None:
        for intent in intents:
            handled = False
            for sink in self.sinks:
                if sink.accepts(intent):
                    try:
                        sink.handle(intent)
                        handled = True
                    except Exception:
                        log.exception("Output %s failed on %s", sink.name, intent)
            if not handled and intent.kind is IntentKind.COMMAND and intent.command is not None:
                key = intent.command.value
                if key not in self._unsupported_logged:
                    self._unsupported_logged.add(key)
                    log.info("No active output supports the command '%s'", key)

    def close(self) -> None:
        for sink in self.sinks:
            try:
                sink.close()
            except Exception:
                log.exception("Closing output %s failed", sink.name)
