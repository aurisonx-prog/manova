"""Command line: horizonx run | replay | demo | collect | evaluate | config | logs | pair | models | doctor."""

from __future__ import annotations

import argparse
import logging
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from horizonx import __version__
from horizonx.config import (
    MODE_NAMES,
    OUTPUT_NAMES,
    Config,
    ConfigError,
    diff_from_defaults,
    dump_toml,
    load_config,
    resolve_config_path,
    save_config,
    user_config_path,
    validate,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="horizonx", description="HorizonX: touchless gesture control for computers and TVs."
    )
    parser.add_argument("--version", action="version", version=f"horizonx {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("-c", "--config", help="TOML config file (see config/horizonx.example.toml)")
        p.add_argument("-m", "--mode", choices=MODE_NAMES)
        p.add_argument("-o", "--output", help=f"comma-separated outputs among: {', '.join(OUTPUT_NAMES)}")
        p.add_argument("--log-level", choices=["DEBUG", "INFO", "WARNING", "ERROR"])

    run = sub.add_parser("run", help="live gesture control from a camera or a video file")
    common(run)
    run.add_argument("--camera", type=int, help="camera index (default 0)")
    run.add_argument("--source", help="video file to use instead of the camera")
    run.add_argument("--dry-run", action="store_true", help="log intents instead of executing them")
    run.add_argument("--no-window", action="store_true", help="no OpenCV debug window")
    run.add_argument("--no-server", action="store_true", help="no WebSocket server")
    run.add_argument("--port", type=int, help="WebSocket server port (default 8765)")
    run.add_argument("--always-on", action="store_true", help="no engagement gesture (2022 prototype behavior)")
    run.add_argument("--record", metavar="FILE.jsonl", help="record landmarks for replay and tests")
    run.add_argument("--no-logs", action="store_true", help="no session logs (see horizonx logs)")

    logs = sub.add_parser("logs", help="read the session logs: latest session diagnosis by default")
    logs.add_argument("session", nargs="?", help="session folder name (default: the latest)")
    logs.add_argument("--list", action="store_true", help="list the sessions kept")
    logs.add_argument("--path", action="store_true", help="only print the logs folder")
    logs.add_argument("--json", action="store_true", help="print summary.json as is")
    logs.add_argument("-c", "--config", help="TOML config file (default: the per-user file)")

    replay = sub.add_parser("replay", help="replay a recorded session through the engine")
    common(replay)
    replay.add_argument("file")
    replay.add_argument("--speed", type=float, default=0.0, help="1 = real time, 0 = as fast as possible")

    demo = sub.add_parser("demo", help="stream a scripted session over the API (no camera needed)")
    common(demo)
    demo.add_argument("--once", action="store_true", help="play the session once instead of looping")
    demo.add_argument("--no-server", action="store_true", help="no WebSocket server")
    demo.add_argument("--port", type=int, help="WebSocket server port (default 8765)")

    collect = sub.add_parser("collect", help="guided recording of labeled gestures with the camera")
    collect.add_argument("--participant", required=True, help="anonymous participant code, e.g. p01")
    collect.add_argument("--script", choices=("default", "quick"), default="default", help="default ~2.5 min, quick ~1 min")
    collect.add_argument("--hand", choices=("right", "left"), help="hand used by the participant")
    collect.add_argument("--distance", type=float, help="distance to the camera in meters")
    collect.add_argument("--light", choices=("normal", "dim", "bright", "backlit"), help="lighting conditions")
    collect.add_argument("--out", default="recordings", help="output folder (default: recordings)")
    collect.add_argument("--camera", type=int, help="camera index (default 0)")
    collect.add_argument("-c", "--config", help="TOML config file")
    collect.add_argument("--log-level", choices=["DEBUG", "INFO", "WARNING", "ERROR"])

    evaluate = sub.add_parser("evaluate", help="measure recognition on labeled recordings")
    evaluate.add_argument("paths", nargs="+", help=".jsonl recordings or folders")
    evaluate.add_argument("--suggest", action="store_true", help="search better pose thresholds")
    evaluate.add_argument("--json", action="store_true", help="machine-readable output")
    evaluate.add_argument("-c", "--config", help="TOML config file to evaluate")

    config = sub.add_parser("config", help="show where settings are saved and what differs from the defaults")
    config.add_argument("-c", "--config", help="TOML config file (default: the per-user file)")
    config.add_argument("--path", action="store_true", help="only print the settings file path")

    pair = sub.add_parser("pair", help="pair a TV once: androidtv (type the code it shows) or lgwebos (accept on the TV)")
    pair.add_argument("device", choices=("androidtv", "lgwebos"))
    pair.add_argument("--host", help="IP address of the TV (default: the one in the settings)")
    pair.add_argument("-c", "--config", help="TOML config file (default: the per-user file, where the address is saved)")

    models = sub.add_parser("models", help="manage model files")
    models_sub = models.add_subparsers(dest="models_command", required=True)
    download = models_sub.add_parser("download", help="download the MediaPipe hand landmarker model")
    download.add_argument("--force", action="store_true")
    models_sub.add_parser("path", help="show where models are looked up")

    doctor = sub.add_parser("doctor", help="check the environment")
    doctor.add_argument("--camera", action="store_true", help="also try to open camera #0")
    return parser


def load_with_overrides(args: argparse.Namespace) -> tuple[Config, Path]:
    """Settings from --config, else from the per-user file; plus where save_config will write."""
    cfg = load_config(resolve_config_path(getattr(args, "config", None)))
    save_path = Path(args.config) if getattr(args, "config", None) else user_config_path()
    if getattr(args, "mode", None):
        cfg.mode = args.mode
    if getattr(args, "output", None):
        cfg.outputs.targets = [o.strip() for o in args.output.split(",") if o.strip()]
    if getattr(args, "log_level", None):
        cfg.log_level = args.log_level
    if getattr(args, "camera", None) is not None and args.command in ("run", "collect"):
        cfg.camera.index = args.camera
    if getattr(args, "no_server", False):
        cfg.server.enabled = False
    if getattr(args, "port", None) is not None:
        cfg.server.port = args.port
    if args.command == "run":
        if args.no_window:
            cfg.debug_window = False
        if args.always_on:
            cfg.engagement.required = False
    validate(cfg)
    return cfg, save_path


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "models":
            return _models(args)
        if args.command == "doctor":
            return _doctor(args)
        if args.command == "config":
            return _config(args)
        if args.command == "pair":
            return _pair(args)
        if args.command == "logs":
            return _logs(args)
        cfg, save_path = load_with_overrides(args)
        if args.command == "evaluate":
            return _evaluate(args, cfg)
        from horizonx.app import run_demo, run_live, run_replay, setup_logging

        setup_logging(cfg.log_level)
        if args.command == "run":
            return run_live(
                cfg, dry_run=args.dry_run, record=args.record, source=args.source,
                config_path=save_path, diagnostics=not args.no_logs,
            )
        if args.command == "demo":
            return run_demo(cfg, loop=not args.once, use_outputs=bool(args.output), config_path=save_path)
        if args.command == "collect":
            return _collect(args, cfg)
        summary = run_replay(cfg, args.file, speed=args.speed, use_outputs=bool(args.output))
        commands = ", ".join(summary["commands"]) or "-"
        print(f"{summary['frames']} frames, {summary['engagements']} engagement(s), commands: {commands}")
        return 0
    except (ConfigError, RuntimeError, OSError, ValueError) as exc:  # tracker, capture and output errors included
        print(f"horizonx: error: {exc}", file=sys.stderr)
        return 2


def _collect(args: argparse.Namespace, cfg: Config) -> int:
    from horizonx.data.collect import run_collect

    extra = {k: v for k, v in (("hand", args.hand), ("distance_m", args.distance), ("light", args.light)) if v is not None}
    path, aborted = run_collect(cfg, participant=args.participant, out_dir=args.out, script=args.script, extra_meta=extra)
    print(f"{'Aborted, partial session' if aborted else 'Session'} saved to {path}")
    print(f"Next: horizonx evaluate {Path(args.out)}")
    return 1 if aborted else 0


def _evaluate(args: argparse.Namespace, cfg: Config) -> int:
    from horizonx.data.evaluate import evaluate, format_report, load_sessions, suggest_thresholds, suggestion_toml

    sessions = load_sessions(args.paths)
    report = evaluate(sessions, cfg)
    result = report.to_dict()
    if args.suggest:
        suggested, before, after = suggest_thresholds(sessions, cfg)
        result["suggestion"] = {"score_before": before, "score_after": after, "toml": suggestion_toml(suggested, cfg.poses)}
    if args.json:
        print(json.dumps(result, indent=2))
        return 0
    print(format_report(report))
    if args.suggest:
        suggestion = result["suggestion"]
        print(f"\nThreshold search: score {suggestion['score_before']:.3f} -> {suggestion['score_after']:.3f}")
        print(suggestion["toml"] or "The current thresholds are already the best found.")
        if suggestion["toml"]:
            print("Paste into your settings file, then check on a participant who was not part of this data.")
    return 0


def _config(args: argparse.Namespace) -> int:
    path = Path(args.config) if args.config else user_config_path()
    if args.path:
        print(path)
        return 0
    state = "exists" if path.exists() else "not created yet: the app writes it with save_config"
    print(f"Settings file: {path} ({state})")
    changed = diff_from_defaults(load_config(path if path.exists() else None))
    print(dump_toml(changed).rstrip() if changed else "All settings are at their default values.")
    return 0


def _logs(args: argparse.Namespace) -> int:
    from horizonx.diagnostics.session import format_summary, list_sessions, logs_dir

    directory = logs_dir(load_config(resolve_config_path(args.config)))
    if args.path:
        print(directory)
        return 0
    sessions = list_sessions(directory)
    if not sessions:
        print(f"No session logs yet in {directory}: run horizonx run first.")
        return 1
    if args.list:
        for folder in sessions:
            summary_path = folder / "summary.json"
            line = folder.name
            if summary_path.exists():
                data = json.loads(summary_path.read_text(encoding="utf-8"))
                st = data["stats"]
                worst = data["diagnosis"][0]["message"] if data.get("diagnosis") else ""
                line += f"  {st['duration_s']:>6} s  {st['fps_median'] or '-':>5} fps  {st['latency_ms_median'] or '-':>5} ms  {worst}"
            print(line)
        return 0
    folder = directory / args.session if args.session else sessions[-1]
    summary_path = folder / "summary.json"
    if not summary_path.exists():
        raise OSError(f"No summary.json in {folder}")
    text = summary_path.read_text(encoding="utf-8")
    if args.json:
        print(text)
        return 0
    print(format_summary(json.loads(text)))
    print(f"\nFiles: {folder}")
    return 0


def _pair(args: argparse.Namespace) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    cfg = load_config(resolve_config_path(args.config))
    section = getattr(cfg.outputs, args.device)
    saved_host = section.host
    section.host = args.host or section.host
    if not section.host:
        raise ConfigError(f"Give the address of the TV: horizonx pair {args.device} --host IP")
    try:
        if args.device == "androidtv":
            from horizonx.outputs.androidtv import pair

            pair(section)
        else:
            from horizonx.outputs.lgwebos import LgWebOsSink

            print(f"Connecting to the LG TV {section.host}...")
            LgWebOsSink(section).pair()
    except KeyboardInterrupt:
        print("\nPairing cancelled.")
        return 1
    print(f"Paired with {section.host}.")
    if section.host != saved_host:
        if args.config:  # a hand-written file keeps its comments: show the line instead of rewriting it
            print(f'Add to {args.config}:\n[outputs.{args.device}]\nhost = "{section.host}"')
        else:
            print(f"TV address saved in {save_config(cfg, user_config_path())}")
    print(f"Next: horizonx run{' -c ' + args.config if args.config else ''} --mode tv --output {args.device}")
    return 0


def _models(args: argparse.Namespace) -> int:
    from horizonx.models import default_model_path, download, models_dir

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if args.models_command == "path":
        model = default_model_path()
        print(f"models dir : {models_dir()}")
        print(f"hand model : {model} ({'present' if model.exists() else 'missing'})")
        return 0
    print(f"OK: {download(force=args.force)}")
    return 0


def _doctor(args: argparse.Namespace) -> int:
    import platform
    import shutil
    from importlib import metadata

    from horizonx.models import default_model_path
    from horizonx.outputs.screen import make_dpi_aware, screen_bounds
    from horizonx.tracking.mediapipe_legacy import legacy_available

    print(f"HorizonX {__version__} | Python {platform.python_version()} | {platform.system()} {platform.release()}")
    for package in ("numpy", "opencv-contrib-python", "opencv-python", "mediapipe", "pynput", "websockets", "androidtvremote2"):
        try:
            version = metadata.version(package)
        except metadata.PackageNotFoundError:
            version = "-"
        print(f"  {package:<24} {version}")
    model = default_model_path()
    print(f"  {'hand model':<24} {'OK' if model.exists() else 'missing (horizonx models download)'}: {model}")
    try:
        from horizonx.tracking.mediapipe_tasks import _load_api

        _load_api()
        print(f"  {'mediapipe Tasks API':<24} OK")
    except Exception as exc:
        print(f"  {'mediapipe Tasks API':<24} ERROR: {exc}")
    print(f"  {'mediapipe legacy API':<24} {'available' if legacy_available() else 'not available'}")
    make_dpi_aware()
    print(f"  {'primary screen':<24} {screen_bounds('primary')}")
    print(f"  {'adb (Android TV)':<24} {shutil.which('adb') or 'not found'}")
    if args.camera:
        import cv2

        from horizonx.capture.sources import _api_preference

        cap = cv2.VideoCapture(0, _api_preference("auto"))
        ok = bool(cap.isOpened() and cap.read()[0])
        cap.release()
        print(f"  {'camera #0':<24} {'OK' if ok else 'cannot open'}")
    return 0
