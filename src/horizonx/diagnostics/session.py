"""Session logs: everything needed to understand a `horizonx run` after the fact.

Each run gets its own folder under the logs directory:

    engine.log        the full text log (DEBUG for horizonx, INFO for libraries)
    events.jsonl      gestures, commands, engagement, errors, plus a "metrics" line every second
    landmarks.jsonl   hand points of every frame (no image), replayable with `horizonx replay`
    summary.json      environment, settings, statistics and an automatic diagnosis

summary.json is rewritten every few seconds, so a crash still leaves one.
`horizonx logs` prints the latest session in a readable form.
"""

from __future__ import annotations

import json
import logging
import platform
import shutil
import threading
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

from horizonx import __version__
from horizonx.config import Config, diff_from_defaults, user_config_path
from horizonx.core.types import HandObservation, Intent, IntentKind, Pose, TrackingResult
from horizonx.gestures.quality import HINTS, hand_hints
from horizonx.gestures.recognizer import HandState

log = logging.getLogger(__name__)

SUMMARY_EVERY_S = 5.0
BRIGHTNESS_EVERY_S = 0.5
MAX_SAMPLES = 200_000  # about 2 hours at 30 fps
EVENT_TOPICS = ("gesture", "intent", "engagement", "calibration", "bindings", "config_changed", "config_saved", "error")
PACKAGES = ("numpy", "opencv-contrib-python", "mediapipe", "pynput", "websockets", "androidtvremote2")


def logs_dir(cfg: Config) -> Path:
    return Path(cfg.diagnostics.dir) if cfg.diagnostics.dir else user_config_path().parent / "logs"


def list_sessions(directory: Path) -> list[Path]:
    """Session folders, oldest first."""
    if not directory.is_dir():
        return []
    return sorted(p for p in directory.iterdir() if p.is_dir() and p.name.startswith("session-"))


def _percentiles(values: list[float], *qs: float) -> list[float | None]:
    if not values:
        return [None for _ in qs]
    arr = np.asarray(values, dtype=float)
    return [round(float(np.percentile(arr, q)), 1) for q in qs]


class _LogCounter(logging.Handler):
    """Counts warnings and errors and keeps the last ones for the summary."""

    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.counts: Counter[str] = Counter()
        self.last: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.counts[record.levelname] += 1
        self.last = [*self.last[-19:], f"{record.levelname} {record.name}: {record.getMessage()}"]


class _LibraryFilter(logging.Filter):
    """DEBUG lines from horizonx only; libraries from INFO."""

    def filter(self, record: logging.LogRecord) -> bool:
        return record.levelno >= logging.INFO or record.name.startswith("horizonx")


class SessionDiagnostics:
    def __init__(self, cfg: Config, *, kind: str = "run", details: dict[str, Any] | None = None) -> None:
        self.cfg = cfg
        self.kind = kind
        self.details = dict(details or {})
        self.started = datetime.now()
        root = logs_dir(cfg)
        name = "session-" + self.started.strftime("%Y%m%d-%H%M%S")
        self.dir = root / name
        suffix = 1
        while self.dir.exists():
            suffix += 1
            self.dir = root / f"{name}-{suffix}"
        self.dir.mkdir(parents=True)
        self._prune(root)
        self._lock = threading.Lock()
        self._events = open(self.dir / "events.jsonl", "w", encoding="utf-8")
        self.recorder = None
        if cfg.diagnostics.record_landmarks:
            from horizonx.recording.jsonl import JsonlRecorder

            self.recorder = JsonlRecorder(self.dir / "landmarks.jsonl", meta={"session": name, "mode": cfg.mode})
        self.camera_info: dict[str, Any] = {}
        self.camera: Any = None  # live Camera: frame rate and automatic adjustments read at summary time
        self._file_handler: logging.Handler | None = None
        self._counter = _LogCounter()
        self._root_level: int | None = None
        self._unsubscribe: Any = None
        self._reset_stats()

    # ------------------------------------------------------------ wiring
    def attach(self, engine: Any) -> None:
        root = logging.getLogger()
        self._root_level = root.level
        for handler in root.handlers:  # the console keeps its level when the root goes to DEBUG
            if handler.level == logging.NOTSET:
                handler.setLevel(root.level or logging.WARNING)
        handler = logging.FileHandler(self.dir / "engine.log", encoding="utf-8")
        handler.setLevel(logging.DEBUG)
        handler.addFilter(_LibraryFilter())
        handler.setFormatter(logging.Formatter("%(asctime)s.%(msecs)03d %(levelname)-7s %(name)s: %(message)s", "%H:%M:%S"))
        root.addHandler(handler)
        root.addHandler(self._counter)
        root.setLevel(logging.DEBUG)
        self._file_handler = handler
        engine.diagnostics = self
        self._unsubscribe = engine.bus.subscribe(self._on_event)
        log.info("Session logs: %s", self.dir)

    def close(self, engine: Any = None) -> None:
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
        if engine is not None and engine.diagnostics is self:
            engine.diagnostics = None
        self.write_summary(final=True)
        if self.recorder is not None:
            self.recorder.close()
        with self._lock:
            if not self._events.closed:
                self._events.close()
        root = logging.getLogger()
        if self._file_handler is not None:
            root.removeHandler(self._file_handler)
            self._file_handler.close()
            self._file_handler = None
        root.removeHandler(self._counter)
        if self._root_level is not None:
            root.setLevel(self._root_level)

    # ------------------------------------------------------------ inputs
    def _write_event(self, data: dict[str, Any]) -> None:
        with self._lock:
            if not self._events.closed:
                self._events.write(json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str) + "\n")

    def _on_event(self, topic: str, payload: dict[str, Any]) -> None:
        if topic not in EVENT_TOPICS:
            return
        self._write_event({"wall": round(time.time(), 3), "topic": topic, **payload})
        if topic == "gesture":
            key = str(payload.get("event", "?"))
            if payload.get("pose"):
                key += ":" + str(payload["pose"])
            if payload.get("direction"):
                key += ":" + str(payload["direction"])
            self.gestures[key] += 1
        elif topic == "engagement" and payload.get("engaged"):
            self.engagements += 1
        elif topic == "error":
            self.api_errors.append(str(payload.get("message")))

    def _reset_stats(self) -> None:
        self.frames = 0
        self.t_first: float | None = None
        self.t_last: float | None = None
        self.intervals: list[float] = []
        self.latencies: list[float] = []
        self.tracking: list[float] = []
        self.brightness: list[float] = []
        self.hand_sizes: list[float] = []
        self.scores: list[float] = []
        self.frames_with_hand = 0
        self.frames_engaged = 0
        self.frames_engaged_no_hand = 0
        self.raw_unknown = 0
        self.raw_changes = 0
        self.pose_frames: Counter[str] = Counter()
        self.hints: Counter[str] = Counter()
        self.commands: Counter[str] = Counter()
        self.gestures: Counter[str] = Counter()
        self.engagements = 0
        self.hand_losses = 0
        self.api_errors: list[str] = []
        self._prev_raw: Pose | None = None
        self._prev_present = False
        self._next_brightness = 0.0
        self._next_metrics: float | None = None
        self._next_summary = time.monotonic() + SUMMARY_EVERY_S
        self._window: dict[str, Any] = self._new_window()

    @staticmethod
    def _new_window() -> dict[str, Any]:
        return {"frames": 0, "hand": 0, "latency": [], "tracking": [], "poses": Counter()}

    def on_step(
        self,
        engine: Any,
        result: TrackingResult,
        frame: np.ndarray | None,
        hand: HandObservation | None,
        state: HandState,
        intents: list[Intent],
        latency_ms: float | None,
    ) -> None:
        t = result.t
        if self.recorder is not None:
            self.recorder.write(result)
        self.frames += 1
        if self.t_last is not None and t > self.t_last:
            self.intervals.append(t - self.t_last)
        self.t_first = t if self.t_first is None else self.t_first
        self.t_last = t
        window = self._window
        window["frames"] += 1
        if len(self.latencies) < MAX_SAMPLES:
            if latency_ms is not None:
                self.latencies.append(latency_ms)
                window["latency"].append(latency_ms)
            if engine.live_clock or engine.last_tracking_ms:
                self.tracking.append(engine.last_tracking_ms)
                window["tracking"].append(engine.last_tracking_ms)
        if frame is not None and time.monotonic() >= self._next_brightness:
            self._next_brightness = time.monotonic() + BRIGHTNESS_EVERY_S
            self.brightness.append(frame_brightness(frame))
        engaged = engine.engagement.engaged
        self.frames_engaged += engaged
        if hand is not None:
            self.frames_with_hand += 1
            window["hand"] += 1
            if len(self.hand_sizes) < MAX_SAMPLES:
                self.hand_sizes.append(state.hand_size)
                self.scores.append(float(hand.score))
            for hint in hand_hints(state, float(hand.score), engine.cfg.quality):
                self.hints[hint] += 1
        elif engaged:
            self.frames_engaged_no_hand += 1
        if self._prev_present and not state.present and engaged:
            self.hand_losses += 1
        self._prev_present = state.present
        if state.raw_pose is Pose.UNKNOWN:
            self.raw_unknown += 1
        if self._prev_raw is not None and state.raw_pose is not self._prev_raw and hand is not None:
            self.raw_changes += 1
        self._prev_raw = state.raw_pose
        if hand is not None:
            self.pose_frames[state.pose.value] += 1
            window["poses"][state.pose.value] += 1
        for intent in intents:
            if intent.kind is IntentKind.COMMAND and intent.command is not None:
                self.commands[intent.command.value] += 1
            elif intent.kind is IntentKind.BUTTON_DOWN:
                self.commands[f"press_{intent.button}"] += 1
            elif intent.kind is IntentKind.SCROLL:
                self.commands["scroll"] += 1
        if self._next_metrics is None:
            self._next_metrics = t + self.cfg.diagnostics.metrics_interval_s
        elif t >= self._next_metrics:
            self._next_metrics = t + self.cfg.diagnostics.metrics_interval_s
            self._write_metrics(engine, t)
        if time.monotonic() >= self._next_summary:
            self._next_summary = time.monotonic() + SUMMARY_EVERY_S
            self.write_summary()

    def _write_metrics(self, engine: Any, t: float) -> None:
        w = self._window
        frames = max(w["frames"], 1)
        data: dict[str, Any] = {
            "wall": round(time.time(), 3),
            "topic": "metrics",
            "t": round(t, 3),
            "fps": round(engine.fps, 1),
            "hand": round(w["hand"] / frames, 2),
            "engaged": engine.engagement.engaged,
            "mode": engine.mode.name,
            "pose": w["poses"].most_common(1)[0][0] if w["poses"] else "none",
        }
        if w["latency"]:
            data["latency_ms"] = _percentiles(w["latency"], 50)[0]
        if w["tracking"]:
            data["tracking_ms"] = _percentiles(w["tracking"], 50)[0]
        if self.brightness:
            data["brightness"] = round(self.brightness[-1], 1)
        self._write_event(data)
        self._window = self._new_window()

    # ------------------------------------------------------------ output
    def summary(self) -> dict[str, Any]:
        duration = (self.t_last - self.t_first) if self.t_first is not None and self.t_last is not None else 0.0
        fps = [1.0 / i for i in self.intervals if i > 0]
        lat50, lat95 = _percentiles(self.latencies, 50, 95)
        trk50, trk95 = _percentiles(self.tracking, 50, 95)
        fps50, fps5 = _percentiles(fps, 50, 5)
        hand_frames = max(self.frames_with_hand, 1)
        stats = {
            "duration_s": round(duration, 1),
            "frames": self.frames,
            "fps_median": fps50,
            "fps_p5": fps5,
            "latency_ms_median": lat50,
            "latency_ms_p95": lat95,
            "tracking_ms_median": trk50,
            "tracking_ms_p95": trk95,
            "brightness_median": _percentiles(self.brightness, 50)[0],
            "brightness_min": round(min(self.brightness), 1) if self.brightness else None,
            "hand_visible_ratio": round(self.frames_with_hand / self.frames, 3) if self.frames else 0.0,
            "engaged_ratio": round(self.frames_engaged / self.frames, 3) if self.frames else 0.0,
            "hand_missing_while_engaged_ratio": round(self.frames_engaged_no_hand / max(self.frames_engaged, 1), 3),
            "hand_losses_while_engaged": self.hand_losses,
            "engagements": self.engagements,
            "hand_size_median": _percentiles(self.hand_sizes, 50)[0] if self.hand_sizes else None,
            "hand_score_median": round(float(np.median(self.scores)), 3) if self.scores else None,
            "raw_unknown_ratio": round(self.raw_unknown / hand_frames, 3),
            "raw_pose_changes_per_s": round(self.raw_changes / duration, 2) if duration > 0 else 0.0,
            "pose_share": {k: round(v / hand_frames, 3) for k, v in self.pose_frames.most_common()},
            "hints_ratio": {h: round(self.hints[h] / hand_frames, 3) for h in HINTS if self.hints[h]},
            "commands": dict(self.commands.most_common()),
            "gestures": dict(self.gestures.most_common()),
        }
        # hand_size is in frame-height units; percentiles round to 0.1, too coarse here
        if self.hand_sizes:
            stats["hand_size_median"] = round(float(np.median(self.hand_sizes)), 3)
        problems = {
            "warnings": self._counter.counts.get("WARNING", 0),
            "errors": self._counter.counts.get("ERROR", 0) + self._counter.counts.get("CRITICAL", 0),
            "last_messages": list(self._counter.last),
            "api_errors": self.api_errors[-10:],
        }
        summary = {
            "session": self.dir.name,
            "kind": self.kind,
            "started": self.started.isoformat(timespec="seconds"),
            "updated": datetime.now().isoformat(timespec="seconds"),
            "finished": False,
            "details": self.details,
            "environment": environment(),
            "camera": self._camera_summary(),
            "settings_changed": diff_from_defaults(self.cfg),
            "stats": stats,
            "problems": problems,
        }
        summary["diagnosis"] = diagnose(summary, self.cfg)
        return summary

    def _camera_summary(self) -> dict[str, Any]:
        info = dict(self.camera_info)
        guard = getattr(self.camera, "guard", None)
        if guard is not None:
            info["adjustments"] = list(guard.adjustments)
        return info

    def write_summary(self, final: bool = False) -> Path:
        summary = self.summary()
        summary["finished"] = final
        path = self.dir / "summary.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(summary, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
        tmp.replace(path)
        return path

    def _prune(self, root: Path) -> None:
        sessions = list_sessions(root)
        for old in sessions[: max(0, len(sessions) - self.cfg.diagnostics.keep_sessions)]:
            shutil.rmtree(old, ignore_errors=True)


def frame_brightness(frame: np.ndarray) -> float:
    """Mean luma (0-255) on a thumbnail: cheap enough to run twice a second."""
    small = frame[:: max(1, frame.shape[0] // 48), :: max(1, frame.shape[1] // 64)]
    if small.ndim == 3:
        b, g, r = small[..., 0], small[..., 1], small[..., 2]
        small = 0.114 * b + 0.587 * g + 0.299 * r
    return round(float(small.mean()), 1)


def environment() -> dict[str, Any]:
    from importlib import metadata

    versions = {}
    for package in PACKAGES:
        try:
            versions[package] = metadata.version(package)
        except metadata.PackageNotFoundError:
            versions[package] = None
    env: dict[str, Any] = {
        "horizonx": __version__,
        "python": platform.python_version(),
        "os": f"{platform.system()} {platform.release()} ({platform.version()})",
        "machine": platform.machine(),
        "cpu": platform.processor(),
        "packages": versions,
    }
    try:
        from horizonx.outputs.screen import screen_bounds

        env["screen"] = list(screen_bounds("primary"))
    except Exception:
        env["screen"] = None
    return env


def diagnose(summary: dict[str, Any], cfg: Config) -> list[dict[str, str]]:
    """Plain-language findings, worst first. Thresholds are rules of thumb, not measurements."""
    s = summary["stats"]
    p = summary["problems"]
    found: list[tuple[int, str, str, str]] = []

    def add(level: int, code: str, message: str, advice: str) -> None:
        found.append((level, code, message, advice))

    if s["frames"] < 30:
        add(1, "short_session", f"Session très courte ({s['frames']} images)", "Rien de fiable à mesurer : refaire un essai d'au moins 30 s.")
    if p["errors"]:
        add(3, "errors", f"{p['errors']} erreur(s) dans le journal", "Voir 'problems.last_messages' et engine.log.")
    fps = s["fps_median"]
    if fps is not None and fps < 0.7 * cfg.camera.fps:
        adjusted = any(a.get("action") == "fixed_exposure" for a in (summary.get("camera") or {}).get("adjustments", []))
        add(3, "low_fps", f"La caméra ne donne que {fps:.0f} images/s au lieu de {cfg.camera.fps}",
            "Chaque mouvement prend du retard. "
            + ("L'exposition a été fixée mais la cadence reste basse : processeur, ou autre réglage du pilote."
               if adjusted else
               "L'exposition automatique est trop longue pour la lumière : laisser camera.fps_guard = true, "
               "ou camera.auto_exposure = false, camera.exposure = -5, camera.brightness = 32."))
    elif s["fps_p5"] is not None and s["fps_p5"] < 0.5 * cfg.camera.fps:
        add(2, "fps_drops", f"Chutes de cadence fréquentes (5 % des images sous {s['fps_p5']:.0f} images/s)",
            "Autre programme qui charge le processeur, ou exposition automatique qui varie avec la lumière.")
    bright = s["brightness_median"]
    if bright is not None and bright < 60:
        add(3 if bright < 40 else 2, "dark", f"Image sombre (luminosité médiane {bright:.0f}/255)",
            "Éclairer la main de face. Une image sombre ralentit la caméra et rend le suivi instable.")
    elif bright is not None and bright > 210:
        add(2, "bright", f"Image très claire (luminosité médiane {bright:.0f}/255)", "Contre-jour ou exposition trop longue : baisser camera.exposure.")
    lat = s["latency_ms_p95"]
    if lat is not None and lat > 100:
        add(2, "latency", f"Latence élevée côté moteur (95 % des images sous {lat:.0f} ms, médiane {s['latency_ms_median']:.0f} ms)",
            "Voir tracking_ms : si le suivi est lent, le processeur est trop chargé.")
    trk = s["tracking_ms_median"]
    if trk is not None and trk > 35:
        add(2, "slow_tracking", f"MediaPipe est lent ({trk:.0f} ms par image)",
            "Processeur chargé ou en économie d'énergie : brancher le portable, fermer les applications lourdes.")
    if s["engaged_ratio"] > 0.2 and s["hand_missing_while_engaged_ratio"] > 0.15:
        add(2, "hand_missing", f"Main perdue {s['hand_missing_while_engaged_ratio']:.0%} du temps pendant l'utilisation",
            "Main hors champ ou mal éclairée : rester dans le cadre orange, éclairer davantage.")
    if s["hand_losses_while_engaged"] >= 5 and s["duration_s"] > 0 and s["hand_losses_while_engaged"] / s["duration_s"] > 0.1:
        add(2, "hand_drops", f"La main décroche souvent ({s['hand_losses_while_engaged']} fois)",
            "Lumière, distance ou main trop près du bord de l'image.")
    if s["frames"] >= 60 and s["hand_visible_ratio"] > 0.2 and s["engagements"] == 0 and cfg.engagement.required:
        add(2, "never_engaged", "La main était visible mais le moteur ne s'est jamais activé",
            f"Montrer la paume ouverte, doigts écartés, {cfg.engagement.hold_s} s face à la caméra.")
    for hint, label, advice in (
        ("too_far", "Main trop loin", "Se rapprocher, ou monter camera.width/height, ou camera.zoom."),
        ("too_close", "Main trop près", "Reculer un peu."),
        ("near_edge", "Main au bord de l'image", "Recentrer la main ou recalibrer la zone (touche c)."),
        ("low_confidence", "Détection peu sûre", "Lumière insuffisante ou main partiellement cachée."),
    ):
        ratio = s["hints_ratio"].get(hint, 0.0)
        if ratio > 0.3:
            add(2, hint, f"{label} sur {ratio:.0%} des images", advice)
    zone = cfg.pointer.zone
    if max(zone[2] - zone[0], zone[3] - zone[1]) > 0.62:
        add(1, "big_zone", f"Zone du curseur grande ({zone[2] - zone[0]:.0%} x {zone[3] - zone[1]:.0%} de l'image)",
            "Grands mouvements du bras pour atteindre les bords : fatigue. Recalibrer en balayant sans forcer.")
    if min(zone[2] - zone[0], zone[3] - zone[1]) < 0.25:
        add(2, "tiny_zone", f"Zone du curseur très petite ({zone[2] - zone[0]:.0%} x {zone[3] - zone[1]:.0%} de l'image)",
            "Le moindre tremblement de la main fait sauter le curseur. Recalibrer (touche c) en balayant largement, "
            "ou revenir à la zone par défaut.")
    if s["raw_unknown_ratio"] > 0.3:
        add(2, "unknown_poses", f"Pose non reconnue sur {s['raw_unknown_ratio']:.0%} des images",
            "Gestes ambigus ou seuils à revoir : rejouer landmarks.jsonl et lancer horizonx evaluate sur une séance collect.")
    if s["raw_pose_changes_per_s"] > 4:
        add(1, "pose_flicker", f"La pose détectée change {s['raw_pose_changes_per_s']:.1f} fois par seconde",
            "Suivi instable (lumière) ou main entre deux poses.")
    if not found:
        add(0, "ok", "Aucun problème détecté automatiquement", "Si quelque chose a mal marché, le décrire : les journaux permettent de rejouer la session.")
    found.sort(key=lambda f: -f[0])
    levels = {0: "ok", 1: "info", 2: "warning", 3: "problem"}
    return [{"level": levels[level], "code": code, "message": message, "advice": advice} for level, code, message, advice in found]


def format_summary(summary: dict[str, Any]) -> str:
    s = summary["stats"]
    cam = summary.get("camera") or {}
    lines = [
        f"Session {summary['session']} ({summary['kind']}, {summary['started']}, {s['duration_s']} s, "
        f"{'terminée' if summary.get('finished') else 'interrompue ou en cours'})",
    ]
    if cam and "width" not in cam:
        lines.append(f"Source : {cam.get('source')}")
    elif cam:
        lines.append(
            f"Caméra : {cam.get('width')}x{cam.get('height')} via {cam.get('backend')}, exposition "
            f"{'auto' if cam.get('auto_exposure') else cam.get('exposure')}, gain {cam.get('gain')}"
        )

    def num(value: Any, unit: str = "") -> str:
        return "-" if value is None else f"{value}{unit}"

    lines += [
        f"Cadence : {num(s['fps_median'])} images/s (5 % sous {num(s['fps_p5'])})",
        f"Latence moteur : médiane {num(s['latency_ms_median'], ' ms')}, 95 % sous {num(s['latency_ms_p95'], ' ms')} "
        f"(suivi MediaPipe {num(s['tracking_ms_median'], ' ms')})",
        f"Luminosité : médiane {num(s['brightness_median'])}/255, minimum {num(s['brightness_min'])}",
        f"Main visible {s['hand_visible_ratio']:.0%} du temps, actif {s['engaged_ratio']:.0%}, "
        f"{s['engagements']} activation(s), {s['hand_losses_while_engaged']} perte(s) de la main",
    ]
    if s["pose_share"]:
        lines.append("Poses : " + ", ".join(f"{k} {v:.0%}" for k, v in list(s["pose_share"].items())[:6]))
    if s["commands"]:
        lines.append("Commandes : " + ", ".join(f"{k} x{v}" for k, v in s["commands"].items()))
    p = summary["problems"]
    lines.append(f"Journal : {p['warnings']} avertissement(s), {p['errors']} erreur(s)")
    lines.append("")
    lines.append("Diagnostic :")
    marks = {"problem": "[!!]", "warning": "[! ]", "info": "[i ]", "ok": "[ok]"}
    for finding in summary["diagnosis"]:
        lines.append(f"  {marks.get(finding['level'], '[  ]')} {finding['message']}")
        lines.append(f"       -> {finding['advice']}")
    if p["last_messages"]:
        lines.append("")
        lines.append("Derniers messages :")
        lines.extend(f"  {m}" for m in p["last_messages"][-8:])
    return "\n".join(lines)
