"""Guided recording scripts: what each participant is asked to do, and when.

Each step is preceded by a short preparation phase whose frames carry no
label, so transitions between gestures never pollute the measurements.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass
from typing import Any

PREP_SECONDS = 2.5

# Labels that are not static poses, and the event each dynamic one should produce.
DYNAMIC_LABELS = {"swipe_left": ("swipe", "left"), "swipe_right": ("swipe", "right"), "taps": ("tap", "pinch")}
SPECIAL_LABELS = ("none", "free", *DYNAMIC_LABELS)


@dataclass(frozen=True, slots=True)
class Step:
    label: str  # a pose name, or: none | free | swipe_left | swipe_right | taps
    seconds: float
    say: str  # instruction shown to the participant
    motion: str = "still"  # still | rotate | move
    expect: int = 0  # events expected during a dynamic step

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


DEFAULT_SCRIPT: tuple[Step, ...] = (
    Step("none", 3, "Retirez la main du champ de la caméra"),
    Step("open_palm", 4, "Paume ouverte face à la caméra, sans bouger"),
    Step("open_palm", 6, "Paume ouverte : tournez et inclinez lentement la main", motion="rotate"),
    Step("fist", 4, "Poing fermé, pouce replié sur les doigts"),
    Step("fist", 5, "Poing fermé : tournez lentement la main", motion="rotate"),
    Step("point", 4, "Index tendu, les autres doigts repliés"),
    Step("point", 5, "Index tendu : déplacez lentement la main", motion="move"),
    Step("victory", 4, "V : index et majeur tendus"),
    Step("rock", 4, "Index et auriculaire tendus"),
    Step("pinch", 4, "Pincez le bout du pouce contre le bout de l'index, et tenez"),
    Step("pinch", 5, "Gardez le pincement et déplacez la main", motion="move"),
    Step("pinch_middle", 4, "Pincez le bout du pouce contre le bout du majeur, et tenez"),
    Step("thumb_up", 4, "Pouce levé, les autres doigts repliés"),
    Step("thumb_down", 4, "Pouce baissé, les autres doigts repliés"),
    Step("free", 12, "Main détendue : bougez-la naturellement, sans faire de geste", motion="move"),
    Step("swipe_left", 7, "Paume ouverte : 3 balayages rapides vers la gauche", expect=3),
    Step("swipe_right", 7, "Paume ouverte : 3 balayages rapides vers la droite", expect=3),
    Step("taps", 8, "Pincez puis relâchez 5 fois, comme des clics", expect=5),
)

QUICK_SCRIPT: tuple[Step, ...] = (
    Step("open_palm", 3, "Paume ouverte face à la caméra"),
    Step("fist", 3, "Poing fermé"),
    Step("point", 3, "Index tendu"),
    Step("victory", 3, "V : index et majeur tendus"),
    Step("pinch", 3, "Pincez pouce et index, et tenez"),
    Step("thumb_up", 3, "Pouce levé"),
    Step("free", 6, "Main détendue, bougez naturellement", motion="move"),
    Step("swipe_left", 5, "2 balayages rapides vers la gauche", expect=2),
    Step("taps", 5, "Pincez puis relâchez 3 fois", expect=3),
)

SCRIPTS: dict[str, tuple[Step, ...]] = {"default": DEFAULT_SCRIPT, "quick": QUICK_SCRIPT}


@dataclass(frozen=True, slots=True)
class Phase:
    index: int  # step index in the script
    step: Step
    start: float
    end: float
    prep: bool  # preparation before the step: frames are not labeled


def build_schedule(steps: Sequence[Step], prep_seconds: float = PREP_SECONDS) -> list[Phase]:
    phases: list[Phase] = []
    t = 0.0
    for index, step in enumerate(steps):
        phases.append(Phase(index, step, t, t + prep_seconds, True))
        t += prep_seconds
        phases.append(Phase(index, step, t, t + step.seconds, False))
        t += step.seconds
    return phases


def phase_at(schedule: Sequence[Phase], elapsed: float) -> Phase | None:
    for phase in schedule:
        if phase.start <= elapsed < phase.end:
            return phase
    return None


def total_seconds(schedule: Sequence[Phase]) -> float:
    return schedule[-1].end if schedule else 0.0


def steps_from_meta(meta: dict[str, Any]) -> list[Step]:
    return [Step(**step) for step in meta.get("steps", [])]
