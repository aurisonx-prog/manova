"""`horizonx evaluate`: measure recognition on labeled recordings and suggest better thresholds.

Every number comes from replaying the recorded landmarks through the same
classifier and recognizer as the live engine.
"""

from __future__ import annotations

import dataclasses
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from horizonx.config import Config, PoseConfig, dump_toml
from horizonx.core.types import GestureType, HandObservation, Pose
from horizonx.data.scripts import DYNAMIC_LABELS, steps_from_meta
from horizonx.gestures.features import HandFeatures, compute_features
from horizonx.gestures.poses import PoseClassifier
from horizonx.gestures.recognizer import GestureRecognizer
from horizonx.recording.jsonl import LabeledFrame, read_session

POSE_LABELS = tuple(p.value for p in Pose if p not in (Pose.NONE, Pose.UNKNOWN))
# Poses that trigger something: seeing one during free movement is a false action.
ACTION_POSES = frozenset(
    {Pose.PINCH, Pose.PINCH_MIDDLE, Pose.FIST, Pose.VICTORY, Pose.ROCK, Pose.THUMB_UP, Pose.THUMB_DOWN}
)

Session = tuple[dict[str, Any], list[LabeledFrame]]


def load_sessions(paths: Iterable[str | Path]) -> list[Session]:
    files: list[Path] = []
    for path in map(Path, paths):
        files.extend(sorted(path.glob("*.jsonl")) if path.is_dir() else [path])
    if not files:
        raise ValueError("No recording found: pass .jsonl files or folders that contain some")
    return [read_session(f) for f in files]


@dataclass
class EventCount:
    expected: int = 0
    detected: int = 0
    wrong: int = 0  # e.g. a swipe in the wrong direction


@dataclass
class Report:
    sessions: int = 0
    confusion: dict[str, Counter[str]] = field(default_factory=lambda: defaultdict(Counter))  # raw, per frame
    stable: dict[str, Counter[str]] = field(default_factory=lambda: defaultdict(Counter))  # after debounce
    expected_frames: Counter[str] = field(default_factory=Counter)
    tracked_frames: Counter[str] = field(default_factory=Counter)
    free_frames: int = 0
    free_false_actions: int = 0
    free_false_events: int = 0
    none_false_detections: int = 0
    events: dict[str, EventCount] = field(default_factory=lambda: defaultdict(EventCount))
    stray_swipes: int = 0

    @property
    def pose_labels(self) -> list[str]:
        return [label for label in POSE_LABELS if self.confusion.get(label)]

    def accuracy(self, label: str, stable: bool = False) -> float | None:
        counts = (self.stable if stable else self.confusion).get(label)
        total = sum(counts.values()) if counts else 0
        return counts[label] / total if counts and total else None

    def macro_accuracy(self, stable: bool = False) -> float | None:
        values = [self.accuracy(label, stable) for label in self.pose_labels]
        known = [v for v in values if v is not None]
        return sum(known) / len(known) if known else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "sessions": self.sessions,
            "poses": {
                label: {
                    "frames": self.expected_frames[label],
                    "tracked": self.tracked_frames[label],
                    "accuracy": self.accuracy(label),
                    "stable_accuracy": self.accuracy(label, stable=True),
                    "predictions": dict(self.confusion[label]),
                }
                for label in self.pose_labels
            },
            "macro_accuracy": self.macro_accuracy(),
            "free": {"frames": self.free_frames, "false_actions": self.free_false_actions, "false_events": self.free_false_events},
            "none": {"frames": self.expected_frames["none"], "false_detections": self.none_false_detections},
            "events": {label: dataclasses.asdict(count) for label, count in self.events.items()},
            "stray_swipes": self.stray_swipes,
        }


def _best_hand(frame: LabeledFrame) -> HandObservation | None:
    hands = frame.result.hands
    return max(hands, key=lambda h: h.score) if hands else None


def evaluate(sessions: Sequence[Session], cfg: Config) -> Report:
    report = Report(sessions=len(sessions))
    for meta, frames in sessions:
        steps = steps_from_meta(meta)
        classifier = PoseClassifier(cfg.poses)
        recognizer = GestureRecognizer(cfg.recognizer)
        counted_steps: set[int] = set()
        for frame in frames:
            hand = _best_hand(frame)
            width, height = frame.result.frame_size
            features = compute_features(hand, frame.result.frame_size) if hand is not None else None
            raw = classifier.classify(features)
            state, events = recognizer.update(
                frame.result.t, raw, features, width / height if height else None, hand.handedness if hand else ""
            )
            label = frame.label
            if label is None:
                continue
            report.expected_frames[label] += 1
            if hand is not None:
                report.tracked_frames[label] += 1
            if label in POSE_LABELS:
                report.confusion[label][raw.value] += 1
                report.stable[label][state.pose.value] += 1
            elif label == "free":
                report.free_frames += 1
                report.free_false_actions += raw in ACTION_POSES
            elif label == "none":
                report.none_false_detections += hand is not None
            dynamic = DYNAMIC_LABELS.get(label)
            if dynamic and frame.step is not None and frame.step not in counted_steps:
                counted_steps.add(frame.step)
                report.events[label].expected += steps[frame.step].expect if frame.step < len(steps) else 0
            for event in events:
                if event.type is GestureType.SWIPE and event.direction is not None:
                    kind, arg = "swipe", event.direction.value
                elif event.type is GestureType.TAP and event.pose is Pose.PINCH:
                    kind, arg = "tap", "pinch"
                else:
                    continue
                if dynamic and dynamic[0] == kind:
                    if dynamic[1] == arg:
                        report.events[label].detected += 1
                    else:
                        report.events[label].wrong += 1
                elif label == "free":
                    report.free_false_events += 1
                elif kind == "swipe":
                    report.stray_swipes += 1
    return report


def _pct(value: float | None) -> str:
    return "   -  " if value is None else f"{100 * value:5.1f}%"


def format_report(report: Report) -> str:
    lines = [f"Sessions: {report.sessions}", "", "Static poses        frames  tracked   raw acc  stable acc  confused with"]
    for label in report.pose_labels:
        counts = report.confusion[label]
        total = sum(counts.values())
        wrong = [(pred, n) for pred, n in counts.most_common() if pred != label][:2]
        confused = ", ".join(f"{pred} {100 * n / total:.0f}%" for pred, n in wrong) or "-"
        tracked = report.tracked_frames[label] / report.expected_frames[label] if report.expected_frames[label] else None
        lines.append(
            f"  {label:<16} {report.expected_frames[label]:>6}  {_pct(tracked)}   {_pct(report.accuracy(label))}"
            f"     {_pct(report.accuracy(label, stable=True))}  {confused}"
        )
    lines.append(f"  {'macro average':<16} {'':>6}  {'':>6}   {_pct(report.macro_accuracy())}     {_pct(report.macro_accuracy(True))}")
    if report.free_frames:
        rate = report.free_false_actions / report.free_frames
        lines += ["", f"Free movement: {report.free_frames} frames, {_pct(rate).strip()} classified as an action pose,"
                      f" {report.free_false_events} unwanted tap(s) or swipe(s)"]
    if report.expected_frames["none"]:
        lines.append(f"No hand: {report.expected_frames['none']} frames, {report.none_false_detections} false detection(s)")
    if report.events:
        lines += ["", "Dynamic gestures    detected / expected   wrong"]
        for label, count in sorted(report.events.items()):
            lines.append(f"  {label:<16} {count.detected:>8} / {count.expected:<8}   {count.wrong:>5}")
    if report.stray_swipes:
        lines.append(f"Swipes detected outside swipe steps: {report.stray_swipes}")
    return "\n".join(lines)


# ---------------------------------------------------------------- threshold search

SEARCH_SPACE: dict[str, tuple[float, ...]] = {
    "pinch_on": (0.20, 0.23, 0.26, 0.29, 0.33, 0.37, 0.41, 0.45),
    "pinch_tip_ratio": (0.4, 0.5, 0.6, 0.7, 0.8),
    "pinch_min_reach": (0.70, 0.75, 0.80, 0.85, 0.90),
    "extended_reach": (1.00, 1.05, 1.10, 1.15, 1.20),
    "curled_reach": (0.85, 0.90, 0.95, 1.00, 1.05),
    "extended_bend": (60.0, 70.0, 80.0, 90.0, 100.0),
    "thumb_max_bend": (40.0, 50.0, 55.0, 60.0, 70.0),
    "thumb_out": (0.35, 0.40, 0.45, 0.50, 0.55, 0.60, 0.70),
    "thumb_vertical": (0.45, 0.50, 0.60, 0.70),
}

Sequences = list[list[tuple[HandFeatures | None, str | None]]]


def _feature_sequences(sessions: Sequence[Session]) -> Sequences:
    """Features of every frame, in order (the pinch rule has memory), with the label to score."""
    sequences: Sequences = []
    for _, frames in sessions:
        sequence = []
        for frame in frames:
            hand = _best_hand(frame)
            features = compute_features(hand, frame.result.frame_size) if hand is not None else None
            label = frame.label if frame.label in POSE_LABELS or frame.label == "free" else None
            sequence.append((features, label))
        sequences.append(sequence)
    return sequences


def objective(sequences: Sequences, poses: PoseConfig) -> float:
    """Average per-pose accuracy, minus half the rate of action poses seen during free movement."""
    correct: Counter[str] = Counter()
    total: Counter[str] = Counter()
    free_total = free_bad = 0
    for sequence in sequences:
        classifier = PoseClassifier(poses)
        for features, label in sequence:
            pose = classifier.classify(features)
            if label is None:
                continue
            if label == "free":
                free_total += 1
                free_bad += pose in ACTION_POSES
                continue
            total[label] += 1
            correct[label] += pose.value == label
    if not total:
        return 0.0
    macro = sum(correct[label] / total[label] for label in total) / len(total)
    return macro - 0.5 * (free_bad / free_total if free_total else 0.0)


def suggest_thresholds(sessions: Sequence[Session], cfg: Config, passes: int = 2) -> tuple[PoseConfig, float, float]:
    """Coordinate descent over the pose thresholds. Returns (suggested, score before, score after)."""
    sequences = _feature_sequences(sessions)
    best = dataclasses.replace(cfg.poses)
    gap = best.pinch_off - best.pinch_on
    before = best_score = objective(sequences, best)
    for _ in range(passes):
        improved = False
        for name, candidates in SEARCH_SPACE.items():
            for value in candidates:
                trial = dataclasses.replace(best, **{name: float(value)})
                if name == "pinch_on":
                    trial = dataclasses.replace(trial, pinch_off=round(trial.pinch_on + gap, 4))
                if trial.curled_reach >= trial.extended_reach:
                    continue
                score = objective(sequences, trial)
                if score > best_score + 1e-4:
                    best, best_score, improved = trial, score, True
        if not improved:
            break
    return best, before, best_score


def suggestion_toml(suggested: PoseConfig, base: PoseConfig) -> str:
    changed = {
        f.name: round(getattr(suggested, f.name), 4)
        for f in dataclasses.fields(PoseConfig)
        if getattr(suggested, f.name) != getattr(base, f.name)
    }
    return dump_toml({"poses": changed}) if changed else ""
