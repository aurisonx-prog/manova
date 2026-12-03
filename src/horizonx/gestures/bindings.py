"""Bindings: data-driven mapping from gesture triggers to commands.

    "tap:pinch"       = "select"
    "hold:fist"       = { command = "back", after = 0.5 }
    "repeat:thumb_up" = { command = "volume_up", after = 0.4, every = 0.25 }
    "swipe:left"      = "left"
    "start:victory"   = "play_pause"

Bindings live in the TOML config and can be changed at runtime through the
WebSocket API, so a settings screen can remap gestures without touching code.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from horizonx.config import ConfigError
from horizonx.core.types import Command, Direction, GestureEvent, GestureType, Pose
from horizonx.gestures.recognizer import HandState

TRIGGER_KINDS = ("tap", "hold", "repeat", "start", "swipe")
DEFAULT_AFTER = {"hold": 0.6, "repeat": 0.5}
BINDABLE_POSES = tuple(p.value for p in Pose if p not in (Pose.NONE, Pose.UNKNOWN))
EVENT_KINDS = {GestureType.TAP: "tap", GestureType.POSE_START: "start", GestureType.SWIPE: "swipe"}


@dataclass(frozen=True, slots=True)
class Binding:
    kind: str
    arg: str
    command: Command
    after: float = 0.0
    every: float = 0.25

    @property
    def trigger(self) -> str:
        return f"{self.kind}:{self.arg}"


def parse_bindings(raw: Mapping[str, Any]) -> list[Binding]:
    if not isinstance(raw, Mapping):
        raise ConfigError("bindings must be a table of trigger = command")
    bindings: list[Binding] = []
    for trigger, value in raw.items():
        kind, sep, arg = str(trigger).partition(":")
        if not sep or kind not in TRIGGER_KINDS:
            raise ConfigError(f"Invalid trigger '{trigger}': expected <kind>:<arg>, kind in {', '.join(TRIGGER_KINDS)}")
        valid = [d.value for d in Direction] if kind == "swipe" else list(BINDABLE_POSES)
        if arg not in valid:
            raise ConfigError(f"Invalid '{arg}' in trigger '{trigger}' (expected one of: {', '.join(valid)})")
        options: Mapping[str, Any] = {}
        if isinstance(value, str):
            command = value
        elif isinstance(value, Mapping):
            unknown = set(value) - {"command", "after", "every"}
            if unknown:
                raise ConfigError(f"Unknown option(s) {sorted(unknown)} in binding '{trigger}'")
            command, options = str(value.get("command", "")), value
        else:
            raise ConfigError(f"Binding '{trigger}' must be a command name or a table")
        try:
            cmd = Command(command)
        except ValueError:
            known = ", ".join(c.value for c in Command)
            raise ConfigError(f"Unknown command '{command}' in binding '{trigger}' (known: {known})") from None
        try:
            after = float(options.get("after", DEFAULT_AFTER.get(kind, 0.0)))
            every = float(options.get("every", 0.25))
        except (TypeError, ValueError):
            raise ConfigError(f"Binding '{trigger}': 'after' and 'every' must be numbers") from None
        if after < 0 or every <= 0:
            raise ConfigError(f"Binding '{trigger}': 'after' must be >= 0 and 'every' > 0")
        bindings.append(Binding(kind, arg, cmd, after, every))
    return bindings


class BindingEngine:
    """Fires commands from events (tap, start, swipe) and held poses (hold, repeat)."""

    def __init__(self, bindings: Iterable[Binding]) -> None:
        self.bindings = list(bindings)
        self._by_event: dict[tuple[str, str], list[Binding]] = {}
        for b in self.bindings:
            if b.kind in ("tap", "start", "swipe"):
                self._by_event.setdefault((b.kind, b.arg), []).append(b)
        self._timed = [b for b in self.bindings if b.kind in ("hold", "repeat")]
        self.reset()

    def reset(self) -> None:
        self._held: dict[int, int] = {}  # timed binding index -> pose instance already fired
        self._repeat: dict[int, tuple[int, float]] = {}  # timed binding index -> (instance, next fire time)

    def update(
        self, state: HandState, events: Iterable[GestureEvent], consumed_instance: int | None = None
    ) -> list[tuple[Command, bool]]:
        """Returns (command, is_repeat) pairs."""
        out: list[tuple[Command, bool]] = []
        for ev in events:
            kind = EVENT_KINDS.get(ev.type)
            arg = ev.direction.value if ev.type is GestureType.SWIPE and ev.direction else (ev.pose.value if ev.pose else "")
            if kind:
                out.extend((b.command, False) for b in self._by_event.get((kind, arg), ()))
        # holds need a visible hand: the tracking grace period must not complete them
        if not state.visible or state.pose_instance == consumed_instance:
            return out
        pose, duration, instance, now = state.pose.value, state.pose_duration, state.pose_instance, state.t
        for i, b in enumerate(self._timed):
            if b.arg != pose or duration < b.after:
                continue
            if b.kind == "hold":
                if self._held.get(i) != instance:
                    self._held[i] = instance
                    out.append((b.command, False))
                continue
            last = self._repeat.get(i)
            if last is None or last[0] != instance:
                self._repeat[i] = (instance, now + b.every)
                out.append((b.command, False))
            elif now >= last[1]:
                due = last[1] + b.every
                self._repeat[i] = (instance, due if due > now else now + b.every)
                out.append((b.command, True))
        return out
