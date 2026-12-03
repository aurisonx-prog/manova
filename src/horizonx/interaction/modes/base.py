"""Interaction modes: policies that turn hand state and gesture events into intents."""

from __future__ import annotations

from collections.abc import Sequence

from horizonx.config import Config
from horizonx.core.types import GestureEvent, Intent
from horizonx.gestures.bindings import Binding, BindingEngine
from horizonx.gestures.recognizer import HandState


class Mode:
    """Discrete commands come from bindings; subclasses add continuous behaviors."""

    name = "base"

    def __init__(self, cfg: Config, bindings: list[Binding]) -> None:
        self.cfg = cfg
        self.bindings = BindingEngine(bindings)

    def set_bindings(self, bindings: list[Binding]) -> None:
        self.bindings = BindingEngine(bindings)

    def set_pointer_zone(self, zone: Sequence[float]) -> None:
        """Modes without a pointer ignore calibration."""

    @property
    def pointer_position(self) -> tuple[float, float] | None:
        return None

    def update(self, state: HandState, events: list[GestureEvent], consumed_instance: int | None = None) -> list[Intent]:
        intents = self.continuous(state, events)
        intents.extend(Intent.cmd(c, repeat=r) for c, r in self.bindings.update(state, events, consumed_instance))
        return intents

    def continuous(self, state: HandState, events: list[GestureEvent]) -> list[Intent]:
        return []

    def release(self) -> list[Intent]:
        """Stop driving outputs (disengage, pause, mode switch): release anything held."""
        self.bindings.reset()
        return []
