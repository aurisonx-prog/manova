"""Minimal thread-safe publish/subscribe bus.

Handlers run synchronously in the publisher's thread (the vision loop), so they
must be fast: the WebSocket server only hands messages over to its own loop.
"""

from __future__ import annotations

import logging
import threading
from typing import Any
from collections.abc import Callable

log = logging.getLogger(__name__)

Handler = Callable[[str, dict[str, Any]], None]


class EventBus:
    def __init__(self) -> None:
        self._handlers: list[Handler] = []
        self._lock = threading.Lock()

    def subscribe(self, handler: Handler) -> Callable[[], None]:
        with self._lock:
            self._handlers.append(handler)

        def unsubscribe() -> None:
            with self._lock:
                if handler in self._handlers:
                    self._handlers.remove(handler)

        return unsubscribe

    def publish(self, topic: str, payload: dict[str, Any]) -> None:
        with self._lock:
            handlers = list(self._handlers)
        for handler in handlers:
            try:
                handler(topic, payload)
            except Exception:  # a broken subscriber must never stop the engine
                log.exception("Event handler failed for topic %r", topic)
