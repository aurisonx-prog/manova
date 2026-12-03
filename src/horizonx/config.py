"""Typed configuration with defaults, loaded from an optional TOML file.

Every motion threshold is expressed in *palm units* (1.0 = apparent length of
the user's palm) so the same settings work at 50 cm from a laptop and at 3 m
from a TV.
"""

from __future__ import annotations

import copy
import dataclasses
import json
import os
import re
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MODE_NAMES = ("desktop", "tv", "presentation")
OUTPUT_NAMES = ("desktop", "log", "adb", "roku", "samsung", "androidtv", "lgwebos")


class ConfigError(ValueError):
    """Invalid configuration (unknown key, wrong type, bad value)."""


@dataclass
class CameraConfig:
    index: int = 0
    width: int = 640
    height: int = 480
    fps: int = 30
    mirror: bool = True  # selfie view: moving the hand right moves the cursor right
    backend: str = "auto"  # auto | dshow | msmf | v4l2 | avfoundation | any
    fourcc: str = "MJPG"  # "" keeps the driver default
    zoom: float = 1.0  # digital zoom (center crop) for far-away users
    # In low light most webcams lengthen the exposure and drop to 15 fps or less.
    # A fixed exposure keeps the frame rate (and the latency) steady; light the hand instead.
    auto_exposure: bool = True  # False = use `exposure` below
    exposure: float = -6.0  # driver units; DirectShow/MSMF: log2 seconds (-6 = 1/64 s, -5 = 1/32 s)
    gain: float = -1.0  # sensor gain to brighten a short exposure; -1 = driver default
    brightness: float = -1.0  # driver brightness (often 0-64); -1 = driver default
    # With auto exposure, if the camera falls under 70 % of `fps`: fix the exposure for
    # `fps` and raise the brightness until the image reaches `target_brightness` (0-255).
    fps_guard: bool = True
    target_brightness: float = 90.0


@dataclass
class TrackingConfig:
    backend: str = "auto"  # auto | tasks | legacy
    model_path: str = ""  # empty -> models/hand_landmarker.task
    max_hands: int = 1
    min_detection: float = 0.5  # lower = finds the hand again sooner (0.6 lost it ~20 % of the time in real sessions)
    min_presence: float = 0.4
    min_tracking: float = 0.4
    preferred_hand: str = "any"  # any | right | left
    swap_handedness: bool = False


@dataclass
class PoseConfig:
    extended_reach: float = 1.10  # wrist->tip / wrist->pip ratio above which a finger is extended
    curled_reach: float = 0.95  # ... below which it is curled
    extended_bend: float = 80.0  # max PIP+DIP flexion (degrees); relaxed real fingers show 35-57
    thumb_max_bend: float = 55.0  # max MCP+IP flexion of an extended thumb
    thumb_out: float = 0.5  # thumb tip to index MCP distance (palm units) of an extended thumb
    thumb_vertical: float = 0.6  # |vertical component| of the thumb direction for thumb up/down
    pinch_on: float = 0.33  # thumb-tip to finger-tip distance (palm units) that starts a pinch
    pinch_off: float = 0.45  # ... that ends it (hysteresis)
    pinch_min_reach: float = 0.80  # the pinching finger must not be curled (fist guard)
    pinch_tip_ratio: float = 0.6  # thumb must be this much closer to the fingertip than to its base
    # Holding a pinch: only the distance (pinch_off) matters much. On real sessions the strict
    # start guards broke 97 of 105 pinches mid-click, as the index bends while pinching.
    pinch_hold_tip_ratio: float = 1.0
    pinch_hold_min_reach: float = 0.6


@dataclass
class RecognizerConfig:
    debounce_s: float = 0.08  # a pose must last this long before it is accepted
    pinch_debounce_s: float = 0.05  # faster for pinches: clicks must feel instant
    lost_s: float = 0.3  # grace period before the hand is declared lost
    tap_max_s: float = 0.4
    tap_max_travel: float = 0.35  # palms
    swipe_poses: list[str] = field(default_factory=lambda: ["open_palm"])
    swipe_window_s: float = 0.3
    swipe_min_dist: float = 1.6  # palms
    swipe_min_speed: float = 5.0  # palms per second
    swipe_axis_ratio: float = 1.8
    swipe_cooldown_s: float = 0.35
    swipe_return_suppress_s: float = 0.8  # ignore the hand coming back after a swipe


@dataclass
class EngagementConfig:
    required: bool = True  # False = always active, like the 2022 prototype
    pose: str = "open_palm"
    hold_s: float = 0.6
    timeout_s: float = 4.0  # disengage after the hand has been absent this long


@dataclass
class PointerConfig:
    zone: list[float] = field(default_factory=lambda: [0.2, 0.15, 0.8, 0.75])  # x0, y0, x1, y1
    min_cutoff: float = 1.5  # One Euro filter: lower = steadier when still, but slow moves lag more
    beta: float = 8.0  # One Euro filter: higher = less lag when moving
    d_cutoff: float = 1.0
    drag_threshold: float = 0.25  # palms of travel while pinching before a drag starts
    release_freeze_s: float = 0.15
    scroll_deadzone: float = 0.35  # palms
    scroll_gain: float = 8.0  # wheel notches per second per palm beyond the dead zone


@dataclass
class JoystickConfig:
    pose: str = "point"
    deadzone: float = 0.6  # palms
    full_range: float = 1.8  # palms of offset giving the fastest repeat
    initial_delay_s: float = 0.45
    max_interval_s: float = 0.35
    min_interval_s: float = 0.08


# trigger -> command, or trigger -> {command, after, every}
# triggers: tap:<pose>, hold:<pose>, repeat:<pose>, start:<pose>, swipe:<direction>
DEFAULT_BINDINGS: dict[str, dict[str, Any]] = {
    "desktop": {
        "tap:pinch_middle": "right_click",
        "hold:rock": {"command": "play_pause", "after": 0.6},
        "repeat:thumb_up": {"command": "volume_up", "after": 0.5, "every": 0.25},
        "repeat:thumb_down": {"command": "volume_down", "after": 0.5, "every": 0.25},
    },
    "tv": {
        "swipe:left": "left",
        "swipe:right": "right",
        "swipe:up": "up",
        "swipe:down": "down",
        "tap:pinch": "select",
        "hold:pinch": {"command": "menu", "after": 1.2},
        "hold:fist": {"command": "back", "after": 0.5},
        "hold:victory": {"command": "play_pause", "after": 0.6},
        "hold:rock": {"command": "home", "after": 0.8},
        "repeat:thumb_up": {"command": "volume_up", "after": 0.4, "every": 0.25},
        "repeat:thumb_down": {"command": "volume_down", "after": 0.4, "every": 0.25},
    },
    "presentation": {
        "swipe:left": "right",  # content follows the hand, like on a phone
        "swipe:right": "left",
        "tap:pinch": "right",
        "hold:victory": {"command": "play_pause", "after": 0.6},
    },
}


@dataclass
class ModeConfig:
    bindings: dict[str, Any] = field(default_factory=dict)  # merged over DEFAULT_BINDINGS


@dataclass
class DesktopOutputConfig:
    screen: str = "primary"  # primary | virtual (all monitors)
    keymap: dict[str, str] = field(default_factory=dict)  # command -> pynput key name or char
    hotkey: str = "<ctrl>+<alt>+h"  # global pause/resume, "" to disable
    pointer_hz: int = 120  # cursor updates per second, gliding between camera frames; 0 = one jump per frame


@dataclass
class AdbOutputConfig:
    adb_path: str = "adb"
    serial: str = ""  # "192.168.1.42:5555" for network debugging, "" = only device


@dataclass
class RokuOutputConfig:
    host: str = ""
    port: int = 8060


@dataclass
class SamsungOutputConfig:
    host: str = ""
    port: int = 8002
    secure: bool = True  # 2018+ models use wss on 8002, older ones ws on 8001
    name: str = "HorizonX"
    token_file: str = ""


@dataclass
class AndroidTvOutputConfig:
    host: str = ""  # pair once with: horizonx pair androidtv --host IP
    api_port: int = 6466
    pair_port: int = 6467
    name: str = "HorizonX"  # client name shown on the TV while pairing
    cert_file: str = ""  # client certificate, "" = ~/.horizonx/androidtv-cert.pem
    key_file: str = ""  # its private key, "" = ~/.horizonx/androidtv-key.pem


@dataclass
class LgWebOsOutputConfig:
    host: str = ""
    key_file: str = ""  # client key returned by the TV, "" = ~/.horizonx/lgwebos-<host>.key
    pointer: bool = True  # desktop mode moves the Magic Remote cursor
    pointer_speed: float = 1.0  # 1.0 = crossing the hand zone crosses the TV screen


@dataclass
class OutputsConfig:
    targets: list[str] = field(default_factory=lambda: ["desktop"])
    desktop: DesktopOutputConfig = field(default_factory=DesktopOutputConfig)
    adb: AdbOutputConfig = field(default_factory=AdbOutputConfig)
    roku: RokuOutputConfig = field(default_factory=RokuOutputConfig)
    samsung: SamsungOutputConfig = field(default_factory=SamsungOutputConfig)
    androidtv: AndroidTvOutputConfig = field(default_factory=AndroidTvOutputConfig)
    lgwebos: LgWebOsOutputConfig = field(default_factory=LgWebOsOutputConfig)


@dataclass
class ServerConfig:
    enabled: bool = True
    host: str = "127.0.0.1"  # keep local; a LAN address requires a token
    port: int = 8765
    token: str = ""
    extra_origins: list[str] = field(default_factory=list)  # e.g. "http://localhost:5173"
    frame_hz: float = 30.0
    status_hz: float = 2.0
    preview_hz: float = 10.0
    preview_quality: int = 60


@dataclass
class QualityConfig:
    """Hints sent to the app so onboarding screens can coach the user."""

    too_far: float = 0.10  # palm shorter than this (frame-height units): "come closer"
    too_close: float = 0.55
    edge_margin: float = 0.06  # palm this close to an image border: tracking may drop
    min_score: float = 0.7


@dataclass
class DiagnosticsConfig:
    """Session logs written by `horizonx run`, read back with `horizonx logs`."""

    enabled: bool = True
    dir: str = ""  # empty -> "logs" next to the per-user settings file
    keep_sessions: int = 20  # older session folders are deleted
    record_landmarks: bool = True  # hand points only, never an image: lets a session be replayed
    metrics_interval_s: float = 1.0


@dataclass
class Config:
    mode: str = "desktop"
    debug_window: bool = True
    log_level: str = "INFO"
    camera: CameraConfig = field(default_factory=CameraConfig)
    tracking: TrackingConfig = field(default_factory=TrackingConfig)
    poses: PoseConfig = field(default_factory=PoseConfig)
    recognizer: RecognizerConfig = field(default_factory=RecognizerConfig)
    engagement: EngagementConfig = field(default_factory=EngagementConfig)
    pointer: PointerConfig = field(default_factory=PointerConfig)
    joystick: JoystickConfig = field(default_factory=JoystickConfig)
    quality: QualityConfig = field(default_factory=QualityConfig)
    modes: dict[str, ModeConfig] = field(default_factory=lambda: {m: ModeConfig() for m in MODE_NAMES})
    outputs: OutputsConfig = field(default_factory=OutputsConfig)
    server: ServerConfig = field(default_factory=ServerConfig)
    diagnostics: DiagnosticsConfig = field(default_factory=DiagnosticsConfig)

    def bindings_for(self, mode: str) -> dict[str, Any]:
        merged = dict(DEFAULT_BINDINGS.get(mode, {}))
        for trigger, value in self.modes.get(mode, ModeConfig()).bindings.items():
            if value in (None, "", "none"):
                merged.pop(trigger, None)
            else:
                merged[trigger] = value
        return merged

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


def load_config(path: str | Path | None = None) -> Config:
    cfg = Config()
    if path:
        try:
            with open(path, "rb") as fh:
                data = tomllib.load(fh)
        except FileNotFoundError as exc:
            raise ConfigError(f"Config file not found: {path}") from exc
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(f"Invalid TOML in {path}: {exc}") from exc
        _apply(cfg, data, "")
    validate(cfg)
    return cfg


# ---------------------------------------------------------------- runtime changes and persistence

# Settings the engine can change while running; everything else needs a restart.
LIVE_PREFIXES = (
    "mode", "poses", "recognizer", "engagement", "pointer", "joystick", "quality", "modes",
    "server.frame_hz", "server.status_hz", "server.preview_hz", "server.preview_quality",
)


def is_live(path: str) -> bool:
    return any(path == p or path.startswith(p + ".") for p in LIVE_PREFIXES)


def user_config_path() -> Path:
    """Per-user settings file: written by `save_config`, loaded automatically at startup."""
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "HorizonX"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / "HorizonX"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "horizonx"
    return base / "config.toml"


def resolve_config_path(explicit: str | Path | None) -> Path | None:
    """An explicit --config wins; otherwise the per-user file, when it exists."""
    if explicit:
        return Path(explicit)
    path = user_config_path()
    return path if path.exists() else None


def apply_changes(cfg: Config, changes: dict[str, Any]) -> Config:
    """Validated copy of `cfg` with a partial update applied, e.g. {"pointer": {"beta": 4.0}}."""
    updated = copy.deepcopy(cfg)
    _apply(updated, changes, "")
    validate(updated)
    return updated


def changed_paths(changes: dict[str, Any], prefix: str = "") -> list[str]:
    """Dotted paths touched by a partial update (bindings and keymaps count as one setting)."""
    paths: list[str] = []
    for key, value in changes.items():
        path = f"{prefix}{key}"
        if isinstance(value, dict) and value and key not in ("bindings", "keymap"):
            paths.extend(changed_paths(value, path + "."))
        else:
            paths.append(path)
    return paths


def bindings_overrides(mode: str, table: dict[str, Any]) -> dict[str, Any]:
    """Express a complete binding table as overrides of the defaults ("none" removes one)."""
    defaults = DEFAULT_BINDINGS.get(mode, {})
    overrides = {trigger: value for trigger, value in table.items() if defaults.get(trigger) != value}
    overrides.update({trigger: "none" for trigger in defaults if trigger not in table})
    return overrides


def diff_from_defaults(cfg: Config) -> dict[str, Any]:
    """Only the settings that differ from the defaults: what `save_config` writes."""
    return _diff(cfg.to_dict(), Config().to_dict())


def _diff(current: dict[str, Any], default: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in current.items():
        base = default.get(key) if isinstance(default, dict) else None
        if isinstance(value, dict) and isinstance(base, dict):
            sub = _diff(value, base)
            if sub:
                out[key] = sub
        elif value != base:
            out[key] = value
    return out


def save_config(cfg: Config, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = (
        "# HorizonX settings: only the values that differ from the defaults.\n"
        "# Written by the engine (save_config); safe to edit by hand.\n\n"
        + dump_toml(diff_from_defaults(cfg))
    )
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)  # atomic: a crash never leaves a half-written file
    return path


_BARE_KEY = re.compile(r"^[A-Za-z0-9_-]+$")
_INLINE_TABLES_IN = ("bindings",)  # binding options stay on one readable line


def _toml_key(key: str) -> str:
    return key if _BARE_KEY.match(key) else json.dumps(key, ensure_ascii=False)


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        text = repr(value)
        return text if any(c in text for c in ".en") else text + ".0"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    if isinstance(value, dict):
        if not value:
            return "{}"
        return "{ " + ", ".join(f"{_toml_key(k)} = {_toml_value(v)}" for k, v in value.items()) + " }"
    raise ConfigError(f"Cannot write {value!r} as TOML")


def dump_toml(data: dict[str, Any]) -> str:
    """Minimal TOML writer for HorizonX settings (tables, scalars, lists, inline tables)."""
    lines: list[str] = []

    def emit(table: dict[str, Any], path: list[str]) -> None:
        inline = bool(path) and path[-1] in _INLINE_TABLES_IN
        scalars = [(k, v) for k, v in table.items() if inline or not isinstance(v, dict)]
        tables = [(k, v) for k, v in table.items() if not inline and isinstance(v, dict)]
        if path and (scalars or not tables):
            lines.extend(["", "[" + ".".join(_toml_key(p) for p in path) + "]"])
        lines.extend(f"{_toml_key(k)} = {_toml_value(v)}" for k, v in scalars)
        for key, value in tables:
            emit(value, [*path, key])

    emit(data, [])
    return "\n".join(lines).lstrip("\n") + "\n"


def _apply(obj: Any, data: Any, prefix: str) -> None:
    if not isinstance(data, dict):
        raise ConfigError(f"'{prefix.rstrip('.') or 'root'}' must be a table")
    fields = {f.name for f in dataclasses.fields(obj)}
    for key, value in data.items():
        where = f"{prefix}{key}"
        if key not in fields:
            raise ConfigError(f"Unknown config key '{where}'")
        current = getattr(obj, key)
        if dataclasses.is_dataclass(current):
            _apply(current, value, where + ".")
        elif isinstance(obj, Config) and key == "modes":
            if not isinstance(value, dict):
                raise ConfigError("'modes' must be a table")
            for mode_name, mode_data in value.items():
                if mode_name not in MODE_NAMES:
                    raise ConfigError(f"Unknown mode '{mode_name}' in [modes] (known: {', '.join(MODE_NAMES)})")
                _apply(obj.modes.setdefault(mode_name, ModeConfig()), mode_data, f"modes.{mode_name}.")
        else:
            setattr(obj, key, _coerce(current, value, where))


def _coerce(current: Any, value: Any, where: str) -> Any:
    def bad(expected: str) -> ConfigError:
        return ConfigError(f"'{where}' must be {expected}, got {value!r}")

    if isinstance(current, bool):
        if not isinstance(value, bool):
            raise bad("true/false")
        return value
    if isinstance(current, int):
        if isinstance(value, bool) or not isinstance(value, int):
            raise bad("an integer")
        return value
    if isinstance(current, float):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise bad("a number")
        return float(value)
    if isinstance(current, str):
        if not isinstance(value, str):
            raise bad("a string")
        return value
    if isinstance(current, list):
        if not isinstance(value, list):
            raise bad("a list")
        return list(value)
    if isinstance(current, dict):
        if not isinstance(value, dict):
            raise bad("a table")
        return dict(value)
    return value


def validate(cfg: Config) -> None:
    if cfg.mode not in MODE_NAMES:
        raise ConfigError(f"Unknown mode '{cfg.mode}' (known: {', '.join(MODE_NAMES)})")
    unknown = [t for t in cfg.outputs.targets if t not in OUTPUT_NAMES]
    if unknown or not cfg.outputs.targets:
        raise ConfigError(f"Invalid outputs.targets {cfg.outputs.targets} (known: {', '.join(OUTPUT_NAMES)})")
    zone = cfg.pointer.zone
    if len(zone) != 4 or not (0 <= zone[0] < zone[2] <= 1 and 0 <= zone[1] < zone[3] <= 1):
        raise ConfigError(f"pointer.zone must be [x0, y0, x1, y1] inside [0, 1], got {zone}")
    if cfg.tracking.backend not in ("auto", "tasks", "legacy"):
        raise ConfigError("tracking.backend must be auto, tasks or legacy")
    if cfg.tracking.preferred_hand not in ("any", "left", "right"):
        raise ConfigError("tracking.preferred_hand must be any, left or right")
    if cfg.outputs.desktop.pointer_hz != 0 and not 30 <= cfg.outputs.desktop.pointer_hz <= 1000:
        raise ConfigError("outputs.desktop.pointer_hz must be 0 (off) or between 30 and 1000")
    if cfg.diagnostics.keep_sessions < 1 or cfg.diagnostics.metrics_interval_s <= 0:
        raise ConfigError("diagnostics.keep_sessions must be >= 1 and diagnostics.metrics_interval_s > 0")
    if cfg.camera.zoom < 1.0:
        raise ConfigError("camera.zoom must be >= 1.0")
    if cfg.poses.pinch_off <= cfg.poses.pinch_on:
        raise ConfigError("poses.pinch_off must be greater than poses.pinch_on")
    if cfg.outputs.desktop.screen not in ("primary", "virtual"):
        raise ConfigError("outputs.desktop.screen must be primary or virtual")
    if cfg.outputs.lgwebos.pointer_speed <= 0:
        raise ConfigError("outputs.lgwebos.pointer_speed must be > 0")
