"""Android TV / Google TV / Fire TV through ADB (developer mode + network debugging).

MVP transport: it works on any Android device, but each `input keyevent`
starts a process on the device (about 0.2 to 0.5 s). Consecutive keys are
batched into one call to keep the joystick usable. For production, prefer
the Android TV Remote protocol v2 (no developer mode, much lower latency).
"""

from __future__ import annotations

import logging
import shutil
import subprocess
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from horizonx.config import AdbOutputConfig
from horizonx.core.types import Command, Intent, IntentKind
from horizonx.outputs.base import OutputError, ThreadedSink

log = logging.getLogger(__name__)

ADB_KEYCODES: dict[Command, int] = {
    Command.UP: 19,
    Command.DOWN: 20,
    Command.LEFT: 21,
    Command.RIGHT: 22,
    Command.SELECT: 23,
    Command.BACK: 4,
    Command.HOME: 3,
    Command.MENU: 82,
    Command.PLAY_PAUSE: 85,
    Command.VOLUME_UP: 24,
    Command.VOLUME_DOWN: 25,
    Command.MUTE: 164,
    Command.NEXT_TRACK: 87,
    Command.PREVIOUS_TRACK: 88,
}
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def keyevent_line(codes: Iterable[int]) -> str:
    return "input keyevent " + " ".join(str(c) for c in codes) + "\n"


class AdbSink(ThreadedSink):
    name = "adb"
    commands = frozenset(ADB_KEYCODES)

    def __init__(self, cfg: AdbOutputConfig) -> None:
        super().__init__()
        self.cfg = cfg
        self._proc: subprocess.Popen[str] | None = None
        found = shutil.which(cfg.adb_path) or (cfg.adb_path if Path(cfg.adb_path).exists() else None)
        if found is None:
            raise OutputError(f"adb not found ('{cfg.adb_path}'): install Android platform-tools or set outputs.adb.adb_path")
        self._adb = found

    def _base(self) -> list[str]:
        return [self._adb] + (["-s", self.cfg.serial] if self.cfg.serial else [])

    def on_start(self) -> None:
        if ":" in self.cfg.serial:  # network debugging: host:port
            out = subprocess.run(
                [self._adb, "connect", self.cfg.serial],
                capture_output=True, text=True, timeout=10, creationflags=_NO_WINDOW,
            )
            log.info("adb connect %s: %s", self.cfg.serial, (out.stdout or out.stderr).strip())
        self._open_shell()

    def _open_shell(self) -> None:
        # one persistent shell instead of one adb process per key
        self._proc = subprocess.Popen(
            self._base() + ["shell"],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            text=True, creationflags=_NO_WINDOW,
        )

    def send_batch(self, intents: list[Intent]) -> None:
        codes = [
            ADB_KEYCODES[i.command]
            for i in intents
            if i.kind is IntentKind.COMMAND and i.command in ADB_KEYCODES
        ]
        if codes:
            self._write(keyevent_line(codes))

    def send(self, intent: Intent) -> None:
        self.send_batch([intent])

    def _write(self, line: str) -> None:
        for _ in range(2):
            if self._proc is None or self._proc.poll() is not None:
                self._open_shell()
            proc: Any = self._proc
            try:
                proc.stdin.write(line)
                proc.stdin.flush()
                return
            except (BrokenPipeError, OSError):
                self._proc = None
        raise OutputError("The adb shell is not responding")

    def close(self) -> None:
        super().close()
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                assert proc.stdin is not None
                proc.stdin.write("exit\n")
                proc.stdin.flush()
                proc.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                proc.kill()
