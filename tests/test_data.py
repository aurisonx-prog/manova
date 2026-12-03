"""Guided collection, labeled recordings, evaluation and threshold search."""

from datetime import datetime

import pytest

from horizonx.config import Config
from horizonx.data.collect import ascii_text, run_collect, session_path
from horizonx.data.evaluate import (
    POSE_LABELS,
    evaluate,
    format_report,
    load_sessions,
    suggest_thresholds,
    suggestion_toml,
)
from horizonx.data.scripts import (
    DEFAULT_SCRIPT,
    QUICK_SCRIPT,
    SPECIAL_LABELS,
    build_schedule,
    phase_at,
    steps_from_meta,
    total_seconds,
)
from horizonx.recording.jsonl import JsonlRecorder, read_jsonl, read_session
from horizonx.simulation import labeled_session


@pytest.fixture(scope="module")
def quick_session():
    return labeled_session(QUICK_SCRIPT)


def test_schedule_alternates_preparation_and_steps():
    schedule = build_schedule(QUICK_SCRIPT, prep_seconds=2.0)
    assert schedule[0].prep and not schedule[1].prep and schedule[1].start == 2.0
    assert total_seconds(schedule) == pytest.approx(sum(s.seconds for s in QUICK_SCRIPT) + 2.0 * len(QUICK_SCRIPT))
    assert phase_at(schedule, 2.5).step.label == "open_palm"
    assert phase_at(schedule, 1e6) is None


def test_every_script_label_is_known():
    for script in (DEFAULT_SCRIPT, QUICK_SCRIPT):
        assert all(step.label in POSE_LABELS or step.label in SPECIAL_LABELS for step in script)


def test_labeled_recording_round_trip(tmp_path, quick_session):
    meta, frames = quick_session
    path = tmp_path / "p01.jsonl"
    with JsonlRecorder(path, meta=meta) as recorder:
        for frame in frames:
            recorder.write(frame.result, label=frame.label, step=frame.step)
    meta_back, frames_back = read_session(path)
    assert steps_from_meta(meta_back) == list(QUICK_SCRIPT)
    assert [f.label for f in frames_back] == [f.label for f in frames]
    assert len(list(read_jsonl(path))) == len(frames)  # plain replay skips the metadata line
    assert load_sessions([tmp_path])[0][0]["participant"] == "synthetic"


def test_evaluation_of_a_perfect_participant(quick_session):
    report = evaluate([quick_session], Config())
    assert report.macro_accuracy() == 1.0
    assert report.free_false_actions == 0 and report.free_false_events == 0
    assert (report.events["swipe_left"].detected, report.events["swipe_left"].expected) == (2, 2)
    assert (report.events["taps"].detected, report.events["taps"].expected) == (3, 3)
    text = format_report(report)
    assert "macro average" in text and "swipe_left" in text


def test_threshold_search_repairs_a_broken_setting(quick_session):
    cfg = Config()
    cfg.poses.pinch_on, cfg.poses.pinch_off = 0.05, 0.17
    assert evaluate([quick_session], cfg).accuracy("pinch") < 0.5
    suggested, before, after = suggest_thresholds([quick_session], cfg)
    assert after > before and suggested.pinch_on > 0.05
    assert "pinch_on" in suggestion_toml(suggested, cfg.poses)
    fixed = Config()
    fixed.poses = suggested
    assert evaluate([quick_session], fixed).accuracy("pinch") == 1.0


def test_collect_refuses_real_names_as_participant_ids():
    with pytest.raises(ValueError, match="anonymous"):
        run_collect(Config(), participant="Jean Dupont")


def test_collect_helpers():
    assert ascii_text("Préparez-vous : pouce levé") == "Preparez-vous : pouce leve"
    assert session_path("rec", "p01", datetime(2026, 10, 16, 9, 5, 7)).name == "p01-20261016-090507.jsonl"
