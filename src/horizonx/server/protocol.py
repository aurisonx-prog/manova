"""WebSocket protocol: topics, client commands and their validation (see docs/PROTOCOL.md)."""

from __future__ import annotations

from typing import Any

from horizonx import PROTOCOL_VERSION, __version__
from horizonx.config import MODE_NAMES, Config, ConfigError, apply_changes
from horizonx.core.types import Command, Pose
from horizonx.gestures.bindings import parse_bindings

TOPICS = (
    "status", "frame", "gesture", "intent", "engagement", "calibration", "bindings",
    "config_changed", "config_saved", "preview", "error",
)
DEFAULT_TOPICS = frozenset(t for t in TOPICS if t != "preview")
ENGINE_COMMANDS = frozenset(
    {"set_mode", "pause", "resume", "toggle_pause", "engage", "disengage", "calibrate", "set_bindings",
     "update_config", "save_config"}
)
CALIBRATION_ACTIONS = ("start", "finish", "cancel", "reset")


class ProtocolError(ValueError):
    """A client message is malformed or not allowed."""


def validate_engine_command(msg: dict[str, Any], cfg: Config | None = None) -> dict[str, Any]:
    """Check a client command before it reaches the engine; returns a clean copy."""
    kind = msg.get("type")
    if kind == "update_config":
        changes = msg.get("changes")
        if not isinstance(changes, dict) or not changes:
            raise ProtocolError("'changes' must be a non-empty object, e.g. {\"pointer\": {\"beta\": 4.0}}")
        try:
            apply_changes(cfg if cfg is not None else Config(), changes)  # validate on a copy
        except ConfigError as exc:
            raise ProtocolError(str(exc)) from exc
        return {"type": kind, "changes": changes}
    if kind == "set_mode":
        mode = msg.get("mode")
        if mode not in MODE_NAMES:
            raise ProtocolError(f"Unknown mode {mode!r} (known: {', '.join(MODE_NAMES)})")
        return {"type": kind, "mode": mode}
    if kind == "calibrate":
        action = msg.get("action")
        if action not in CALIBRATION_ACTIONS:
            raise ProtocolError(f"Unknown calibration action {action!r} (known: {', '.join(CALIBRATION_ACTIONS)})")
        return {"type": kind, "action": action}
    if kind == "set_bindings":
        mode, bindings = msg.get("mode"), msg.get("bindings")
        if mode not in MODE_NAMES:
            raise ProtocolError(f"Unknown mode {mode!r} (known: {', '.join(MODE_NAMES)})")
        try:
            parse_bindings(bindings if bindings is not None else {})
        except ConfigError as exc:
            raise ProtocolError(str(exc)) from exc
        return {"type": kind, "mode": mode, "bindings": dict(bindings or {})}
    if kind in ENGINE_COMMANDS:
        return {"type": kind}
    raise ProtocolError(f"Unknown message type {kind!r}")


def hello_message(engine: Any) -> dict[str, Any]:
    return {
        "type": "hello",
        "protocol": PROTOCOL_VERSION,
        "version": __version__,
        "modes": list(MODE_NAMES),
        "poses": [p.value for p in Pose],
        "commands": [c.value for c in Command],
        "topics": list(TOPICS),
        "status": engine.status(),
    }
