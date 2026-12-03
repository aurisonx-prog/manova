"""The engine: one step per frame, from tracking results to executed intents.

    TrackingResult -> features -> pose -> recognizer (events) -> engagement
                   -> mode (intents) -> router (outputs)  +  event bus (UI)

Only the engine thread mutates engine state. Other threads (WebSocket
server, hotkey listener) talk to it through `submit()`.
"""

from __future__ import annotations

import base64
import dataclasses
import logging
import math
import queue
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

import numpy as np

from horizonx.config import (
    MODE_NAMES,
    Config,
    ConfigError,
    PointerConfig,
    apply_changes,
    bindings_overrides,
    changed_paths,
    is_live,
    save_config,
    user_config_path,
)
from horizonx.core.events import EventBus
from horizonx.core.landmarks import PALM_POINTS
from horizonx.core.types import GestureEvent, HandObservation, Intent, IntentKind, TrackingResult
from horizonx.gestures.bindings import parse_bindings
from horizonx.gestures.features import compute_features
from horizonx.gestures.poses import PoseClassifier
from horizonx.gestures.quality import hand_hints
from horizonx.gestures.recognizer import GestureRecognizer, HandState
from horizonx.interaction.engagement import Engagement
from horizonx.interaction.modes import Mode, create_mode
from horizonx.interaction.pointer import zone_from_samples
from horizonx.outputs.base import Router

log = logging.getLogger(__name__)


class Engine:
    def __init__(
        self,
        cfg: Config,
        router: Router,
        bus: EventBus | None = None,
        recorder: Any = None,
        config_path: str | Path | None = None,
    ) -> None:
        self.cfg = cfg
        self.router = router
        self.bus = bus or EventBus()
        self.recorder = recorder
        self.config_path = Path(config_path) if config_path else user_config_path()  # where save_config writes
        self._build_components()
        self.paused = False
        self.stop_requested = False
        self.fps = 0.0
        # Live camera only: result.t is then a time.monotonic() capture timestamp
        self.live_clock = False
        self.latency_ms = 0.0  # capture -> intents handed to the outputs (smoothed)
        self.tracking_ms = 0.0  # time spent in the hand tracker (smoothed)
        self.last_tracking_ms = 0.0
        self.diagnostics: Any = None  # SessionDiagnostics, fed after every frame
        self.last_hand: HandObservation | None = None
        self.last_command: tuple[str, float] | None = None
        self.preview_wanted: Callable[[], bool] = lambda: False
        self._commands: queue.SimpleQueue[dict[str, Any]] = queue.SimpleQueue()
        self._calibration: list[tuple[float, float]] | None = None
        self._last_t: float | None = None
        self._next_frame_pub = -math.inf
        self._next_status_pub = -math.inf
        self._next_preview = -math.inf

    def _build_components(self) -> None:
        """(Re)create everything derived from the live settings."""
        cfg = self.cfg
        self.classifier = PoseClassifier(cfg.poses)
        self.recognizer = GestureRecognizer(cfg.recognizer)
        self.engagement = Engagement(cfg.engagement)
        self.modes: dict[str, Mode] = {name: create_mode(name, cfg) for name in MODE_NAMES}
        self.mode = self.modes[cfg.mode]

    # ------------------------------------------------------------ public API
    def submit(self, command: dict[str, Any]) -> None:
        """Queue a control command (thread-safe). Applied at the next frame."""
        self._commands.put(command)

    @property
    def state(self) -> HandState:
        return self.recognizer.state

    @property
    def calibrating(self) -> bool:
        return self._calibration is not None

    def note_tracking(self, seconds: float) -> None:
        self.last_tracking_ms = seconds * 1000.0
        self.tracking_ms = _smooth(self.tracking_ms, self.last_tracking_ms)

    def status(self) -> dict[str, Any]:
        st = self.recognizer.state
        latency = (
            {"latency_ms": round(self.latency_ms, 1), "tracking_ms": round(self.tracking_ms, 1)}
            if self.live_clock
            else {}
        )
        return {
            "mode": self.mode.name,
            "engaged": self.engagement.engaged,
            "paused": self.paused,
            "calibrating": self.calibrating,
            "fps": round(self.fps, 1),
            "hand": st.present,
            "pose": st.pose.value,
            "outputs": self.router.names,
            **latency,
        }

    def bindings_snapshot(self) -> dict[str, dict[str, Any]]:
        snapshot: dict[str, dict[str, Any]] = {}
        for name, mode in self.modes.items():
            snapshot[name] = {
                b.trigger: {"command": b.command.value, "after": b.after, "every": b.every}
                if b.kind in ("hold", "repeat")
                else b.command.value
                for b in mode.bindings.bindings
            }
        return snapshot

    # ------------------------------------------------------------ main loop
    def run(self, results: Iterable[tuple[np.ndarray | None, TrackingResult]], overlay: Any = None) -> None:
        try:
            for frame, result in results:
                self.step(result, frame)
                if overlay is not None and frame is not None:
                    action = overlay.show(frame, self)
                    if action == "quit":
                        break
                    if isinstance(action, dict):
                        self.submit(action)
                if self.stop_requested:
                    break
        finally:
            self.router.dispatch(self.mode.release())

    def step(self, result: TrackingResult, frame: np.ndarray | None = None) -> list[Intent]:
        self._drain_commands()
        t = result.t
        if self._last_t is not None and t > self._last_t:
            instant = 1.0 / (t - self._last_t)
            self.fps = instant if self.fps == 0 else 0.9 * self.fps + 0.1 * instant
        self._last_t = t
        if self.recorder is not None:
            self.recorder.write(result)

        hand = self._select_hand(result)
        self.last_hand = hand
        width, height = result.frame_size
        features = compute_features(hand, result.frame_size) if hand is not None else None
        raw_pose = self.classifier.classify(features)
        state, events = self.recognizer.update(
            t, raw_pose, features, width / height if height else None, hand.handedness if hand else ""
        )

        intents: list[Intent] = []
        if self._calibration is not None and state.visible and state.raw_position is not None:
            self._calibration.append(state.raw_position)
        transition = self.engagement.update(state)
        if transition:
            intents.extend(self._on_engagement(transition))
        if self.engagement.engaged and not self.paused and self._calibration is None:
            intents.extend(self.mode.update(state, events, self.engagement.consumed_instance))
        self.router.dispatch(intents)
        latency = (time.monotonic() - t) * 1000.0 if self.live_clock else None
        if latency is not None:
            self.latency_ms = _smooth(self.latency_ms, latency)
        self._publish(t, result, frame, hand, state, events, intents)
        if self.diagnostics is not None:
            self.diagnostics.on_step(self, result, frame, hand, state, intents, latency)
        return intents

    # ------------------------------------------------------------ internals
    def _select_hand(self, result: TrackingResult) -> HandObservation | None:
        hands = list(result.hands)
        preferred = self.cfg.tracking.preferred_hand
        if preferred != "any":
            hands = [h for h in hands if h.handedness.lower() == preferred]
        if not hands:
            return None
        position = self.recognizer.state.position
        if len(hands) > 1 and position is not None:
            px, py = position

            def distance(h: HandObservation) -> float:
                cx, cy = h.landmarks[list(PALM_POINTS), :2].mean(axis=0)
                return float((cx - px) ** 2 + (cy - py) ** 2)

            return min(hands, key=distance)  # keep following the hand already in control
        return max(hands, key=lambda h: h.score)

    def _on_engagement(self, transition: str) -> list[Intent]:
        engaged = transition == "engaged"
        log.info("Engagement: %s", transition)
        self.bus.publish("engagement", {"engaged": engaged})
        self._next_status_pub = -math.inf
        return [] if engaged else self.mode.release()

    def _drain_commands(self) -> None:
        while True:
            try:
                command = self._commands.get_nowait()
            except queue.Empty:
                return
            try:
                self._apply(command)
            except (ConfigError, ValueError, KeyError, TypeError, OSError) as exc:
                log.warning("Rejected command %s: %s", command.get("type"), exc)
                self.bus.publish("error", {"message": str(exc), "command": command.get("type")})
            self._next_status_pub = -math.inf

    def _apply(self, command: dict[str, Any]) -> None:
        kind = command.get("type")
        if kind == "set_mode":
            self.set_mode(str(command["mode"]))
        elif kind in ("pause", "resume", "toggle_pause"):
            self.set_paused(not self.paused if kind == "toggle_pause" else kind == "pause")
        elif kind in ("engage", "disengage"):
            transition = self.engagement.force(kind == "engage", self.recognizer.state)
            if transition:
                self.router.dispatch(self._on_engagement(transition))
        elif kind == "calibrate":
            self._calibrate(str(command.get("action", "")))
        elif kind == "set_bindings":
            mode = str(command["mode"])
            if mode not in self.modes:
                raise ConfigError(f"Unknown mode '{mode}'")
            table = dict(command["bindings"])
            self.modes[mode].set_bindings(parse_bindings(table))
            self.cfg.modes[mode].bindings = bindings_overrides(mode, table)  # so save_config keeps it
            self.bus.publish("bindings", {"mode": mode, "bindings": self.bindings_snapshot()[mode]})
        elif kind == "update_config":
            self.update_config(dict(command["changes"]))
        elif kind == "save_config":
            path = save_config(self.cfg, self.config_path)
            log.info("Settings saved to %s", path)
            self.bus.publish("config_saved", {"path": str(path)})
        elif kind == "quit":
            self.stop_requested = True
        else:
            raise ValueError(f"Unknown command '{kind}'")

    def update_config(self, changes: dict[str, Any]) -> dict[str, list[str]]:
        """Apply a partial settings update while running (validated first, all or nothing)."""
        updated = apply_changes(self.cfg, changes)
        paths = changed_paths(changes)
        self.router.dispatch(self.mode.release())
        engaged = self.engagement.engaged
        for f in dataclasses.fields(Config):  # mutate in place: other threads keep the same object
            setattr(self.cfg, f.name, getattr(updated, f.name))
        self._build_components()
        if engaged:
            self.engagement.engaged = True
        result = {
            "applied": [p for p in paths if is_live(p)],
            "restart_required": [p for p in paths if not is_live(p)],
        }
        log.info("Settings updated: %s", ", ".join(paths))
        self.bus.publish("config_changed", result)
        return result

    def set_mode(self, name: str) -> None:
        if name not in self.modes:
            raise ConfigError(f"Unknown mode '{name}' (known: {', '.join(self.modes)})")
        self.cfg.mode = name  # remembered by save_config
        if name == self.mode.name:
            return
        self.router.dispatch(self.mode.release())
        self.mode = self.modes[name]
        log.info("Mode: %s", name)

    def set_paused(self, paused: bool) -> None:
        if paused == self.paused:
            return
        self.paused = paused
        if paused:
            self.router.dispatch(self.mode.release())
        log.info("Paused" if paused else "Resumed")

    def _calibrate(self, action: str) -> None:
        if action == "start":
            self.router.dispatch(self.mode.release())
            self._calibration = []
            self.bus.publish("calibration", {"state": "started"})
        elif action == "finish":
            if self._calibration is None:
                raise ValueError("Calibration was not started")
            samples, self._calibration = self._calibration, None
            zone = zone_from_samples(samples)
            self._set_zone(zone)
            self.bus.publish("calibration", {"state": "done", "zone": list(zone), "samples": len(samples)})
        elif action == "cancel":
            self._calibration = None
            self.bus.publish("calibration", {"state": "cancelled"})
        elif action == "reset":
            zone = tuple(PointerConfig().zone)
            self._set_zone(zone)
            self.bus.publish("calibration", {"state": "reset", "zone": list(zone)})
        else:
            raise ValueError(f"Unknown calibration action '{action}'")

    def _set_zone(self, zone: tuple[float, ...]) -> None:
        self.cfg.pointer.zone = list(zone)
        for mode in self.modes.values():
            mode.set_pointer_zone(zone)
        log.info("Pointer zone: %s", list(zone))

    def _publish(
        self,
        t: float,
        result: TrackingResult,
        frame: np.ndarray | None,
        hand: HandObservation | None,
        state: HandState,
        events: list[GestureEvent],
        intents: list[Intent],
    ) -> None:
        bus = self.bus
        for event in events:
            bus.publish("gesture", event.to_dict())
        for intent in intents:
            if intent.kind is IntentKind.POINTER_MOVE:
                continue
            if intent.kind is IntentKind.COMMAND and intent.command is not None:
                self.last_command = (intent.command.value, t)
            bus.publish("intent", intent.to_dict())
        server = self.cfg.server
        if t >= self._next_frame_pub:
            self._next_frame_pub = t + 1.0 / max(server.frame_hz, 0.1)
            bus.publish("frame", self._frame_payload(t, result, hand, state))
        if t >= self._next_status_pub:
            self._next_status_pub = t + 1.0 / max(server.status_hz, 0.1)
            bus.publish("status", self.status())
        if frame is not None and t >= self._next_preview and self.preview_wanted():
            self._next_preview = t + 1.0 / max(server.preview_hz, 0.1)
            payload = encode_preview(frame, server.preview_quality)
            if payload is not None:
                bus.publish("preview", payload)

    def _frame_payload(
        self, t: float, result: TrackingResult, hand: HandObservation | None, state: HandState
    ) -> dict[str, Any]:
        pointer = self.mode.pointer_position
        payload: dict[str, Any] = {
            "t": round(t, 4),
            "size": list(result.frame_size),
            "engaged": self.engagement.engaged,
            "pointer": [round(pointer[0], 4), round(pointer[1], 4)] if pointer else None,
            "hand": None,
        }
        if hand is not None:
            payload["hand"] = {
                "handedness": hand.handedness,
                "score": round(float(hand.score), 3),
                "landmarks": np.round(hand.landmarks, 4).tolist(),
                "palm": [round(v, 4) for v in state.raw_position] if state.raw_position else None,
                "size": round(state.hand_size, 4),
                "pose": state.pose.value,
                "raw_pose": state.raw_pose.value,
                "pose_duration": round(state.pose_duration, 3),
                "hints": hand_hints(state, float(hand.score), self.cfg.quality),
            }
        return payload


def _smooth(current: float, sample: float) -> float:
    return sample if current == 0 else 0.9 * current + 0.1 * sample


def encode_preview(frame: np.ndarray, quality: int) -> dict[str, Any] | None:
    """Small JPEG of the (mirrored) camera image for onboarding screens."""
    import cv2

    h, w = frame.shape[:2]
    if w > 480:
        frame = cv2.resize(frame, (480, int(h * 480 / w)))
    ok, buffer = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, int(quality)])
    if not ok:
        return None
    return {"w": frame.shape[1], "h": frame.shape[0], "jpeg": base64.b64encode(buffer.tobytes()).decode("ascii")}
