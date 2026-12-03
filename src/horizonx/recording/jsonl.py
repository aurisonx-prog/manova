"""Record landmark streams as JSON Lines and replay them.

Recordings make bugs reproducible, feed regression tests and build datasets
for learned gesture models, without storing a single camera image.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from horizonx.core.types import HandObservation, TrackingResult


def result_to_dict(result: TrackingResult) -> dict[str, Any]:
    return {
        "t": round(result.t, 4),
        "size": list(result.frame_size),
        "hands": [
            {
                "lm": np.round(h.landmarks, 5).tolist(),
                "world": None if h.world is None else np.round(h.world, 5).tolist(),
                "hand": h.handedness,
                "score": round(float(h.score), 3),
            }
            for h in result.hands
        ],
    }


def result_from_dict(data: dict[str, Any]) -> TrackingResult:
    hands = tuple(
        HandObservation(
            np.asarray(h["lm"], dtype=np.float32),
            None if h.get("world") is None else np.asarray(h["world"], dtype=np.float32),
            h.get("hand", "Unknown"),
            float(h.get("score", 1.0)),
        )
        for h in data.get("hands", [])
    )
    width, height = data["size"]
    return TrackingResult(float(data["t"]), (int(width), int(height)), hands)


@dataclass(frozen=True, slots=True)
class LabeledFrame:
    """A recorded frame with the gesture the participant was asked to perform (None = transition)."""

    result: TrackingResult
    label: str | None = None
    step: int | None = None


class JsonlRecorder:
    """One JSON object per frame; an optional first line {"meta": {...}} describes the session."""

    def __init__(self, path: str | Path, meta: dict[str, Any] | None = None) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = open(self.path, "w", encoding="utf-8")
        self.count = 0
        if meta is not None:
            self._fh.write(json.dumps({"meta": meta}, ensure_ascii=False, separators=(",", ":")) + "\n")

    def write(self, result: TrackingResult, label: str | None = None, step: int | None = None) -> None:
        data = result_to_dict(result)
        if label is not None:
            data["label"] = label
        if step is not None:
            data["step"] = step
        self._fh.write(json.dumps(data, separators=(",", ":")) + "\n")
        self.count += 1

    def close(self) -> None:
        if not self._fh.closed:
            self._fh.close()

    def __enter__(self) -> JsonlRecorder:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def read_jsonl(path: str | Path, speed: float = 0.0) -> Iterator[TrackingResult]:
    """Replay a recording. speed=1 is real time, 0 is as fast as possible.

    The engine only uses recorded timestamps, so the outcome does not depend
    on the replay speed.
    """
    first_t: float | None = None
    start_wall = 0.0
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            data = json.loads(line)
            if "meta" in data:
                continue
            result = result_from_dict(data)
            if speed > 0:
                if first_t is None:
                    first_t, start_wall = result.t, time.monotonic()
                delay = start_wall + (result.t - first_t) / speed - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
            yield result


def read_session(path: str | Path) -> tuple[dict[str, Any], list[LabeledFrame]]:
    """Read a labeled recording (from `horizonx collect`): its metadata and every frame."""
    meta: dict[str, Any] = {}
    frames: list[LabeledFrame] = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            data = json.loads(line)
            if "meta" in data:
                meta = dict(data["meta"])
                continue
            frames.append(LabeledFrame(result_from_dict(data), data.get("label"), data.get("step")))
    return meta, frames
