"""Output sinks: where intents are executed (this PC, a TV on the network, a log)."""

from __future__ import annotations

from horizonx.config import ConfigError, OutputsConfig
from horizonx.outputs.base import OutputError, Router, Sink, ThreadedSink
from horizonx.outputs.log_sink import LogSink

__all__ = ["LogSink", "OutputError", "Router", "Sink", "ThreadedSink", "create_sinks"]


def create_sinks(cfg: OutputsConfig, dry_run: bool = False) -> list[Sink]:
    """Build the configured sinks. Imports are lazy: a TV-only setup never loads pynput."""
    if dry_run:
        return [LogSink()]
    sinks: list[Sink] = []
    for name in cfg.targets:
        if name == "log":
            sinks.append(LogSink())
        elif name == "desktop":
            from horizonx.outputs.desktop import DesktopSink

            sinks.append(DesktopSink(cfg.desktop))
        elif name == "adb":
            from horizonx.outputs.adb import AdbSink

            sinks.append(AdbSink(cfg.adb))
        elif name == "roku":
            from horizonx.outputs.roku import RokuSink

            sinks.append(RokuSink(cfg.roku))
        elif name == "samsung":
            from horizonx.outputs.samsung import SamsungSink

            sinks.append(SamsungSink(cfg.samsung))
        elif name == "androidtv":
            from horizonx.outputs.androidtv import AndroidTvSink

            sinks.append(AndroidTvSink(cfg.androidtv))
        elif name == "lgwebos":
            from horizonx.outputs.lgwebos import LgWebOsSink

            sinks.append(LgWebOsSink(cfg.lgwebos))
        else:
            raise ConfigError(f"Unknown output '{name}'")
    return sinks
