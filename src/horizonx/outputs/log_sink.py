"""Log output: records intents instead of executing them (dry runs, demos, tests)."""

from __future__ import annotations

import logging
from collections import deque

from horizonx.core.types import Command, Intent, IntentKind
from horizonx.outputs.base import Sink

log = logging.getLogger("horizonx.intents")


class LogSink(Sink):
    name = "log"
    supports_pointer = True
    commands = frozenset(Command)

    def __init__(self, history: int = 10_000) -> None:
        self.history: deque[Intent] = deque(maxlen=history)

    def handle(self, intent: Intent) -> None:
        self.history.append(intent)
        if intent.kind is IntentKind.POINTER_MOVE:
            log.debug("pointer %.3f, %.3f", intent.x, intent.y)
        else:
            log.info("%s", intent.to_dict())

    def commands_seen(self) -> list[Command]:
        return [i.command for i in self.history if i.kind is IntentKind.COMMAND and i.command is not None]
