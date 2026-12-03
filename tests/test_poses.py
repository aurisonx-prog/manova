from dataclasses import replace

import pytest
from horizonx.simulation import POSES, make_hand

from horizonx.config import PoseConfig
from horizonx.core.types import Pose
from horizonx.gestures.features import compute_features
from horizonx.gestures.poses import PoseClassifier

FRAME = (640, 480)


def classify(hand):
    return PoseClassifier(PoseConfig()).classify(compute_features(hand, FRAME))


@pytest.mark.parametrize("pose", list(POSES))
def test_each_pose_is_recognized(pose):
    assert classify(make_hand(pose)) is Pose(pose)


@pytest.mark.parametrize("pose", ["open_palm", "fist", "point", "victory", "rock", "pinch", "pinch_middle"])
@pytest.mark.parametrize("roll", [-60, -30, 30, 60, 90])
@pytest.mark.parametrize(("pitch", "yaw"), [(-25, 0), (25, 25), (0, -25)])
def test_rotation_invariance(pose, roll, pitch, yaw):
    assert classify(make_hand(pose, roll=roll, pitch=pitch, yaw=yaw)) is Pose(pose)


@pytest.mark.parametrize("pose", list(POSES))
@pytest.mark.parametrize("world", [True, False])
def test_near_and_far_with_or_without_world_landmarks(pose, world):
    for scale in (350, 2000):
        assert classify(make_hand(pose, scale=scale, world=world)) is Pose(pose)


def test_no_hand_is_none():
    assert PoseClassifier(PoseConfig()).classify(None) is Pose.NONE


def test_pinch_hysteresis():
    classifier = PoseClassifier(PoseConfig())
    features = compute_features(make_hand("pinch"), FRAME)
    assert classifier.classify(features) is Pose.PINCH
    loosened = replace(features, pinch={"index": 0.40, "middle": 1.0})  # between pinch_on and pinch_off
    assert classifier.classify(loosened) is Pose.PINCH  # an ongoing pinch holds
    classifier.reset()
    assert classifier.classify(loosened) is not Pose.PINCH  # but would not start


def legacy_fingers_up(hand, frame=FRAME):
    """The 2022 heuristic (HandTrackingModule.fingersUp), kept to document its limits."""
    w, h = frame
    lm = [(i, int(x * w), int(y * h)) for i, (x, y, _) in enumerate(hand.landmarks)]
    fingers = [1 if lm[4][1] > lm[3][1] else 0]
    fingers += [1 if lm[tip][2] < lm[tip - 2][2] else 0 for tip in (8, 12, 16, 20)]
    return fingers


def test_legacy_heuristic_breaks_when_the_hand_tilts_but_the_new_classifier_does_not():
    tilted = make_hand("open_palm", roll=100)
    assert legacy_fingers_up(make_hand("open_palm"))[1:] == [1, 1, 1, 1]
    assert legacy_fingers_up(tilted)[1:] != [1, 1, 1, 1]
    assert classify(tilted) is Pose.OPEN_PALM


def test_real_open_hand_with_folded_thumb_is_not_a_pinch():
    """Regression on real MediaPipe data: the thumb lies near the index tip but also near its base."""
    import json
    from pathlib import Path

    from horizonx.recording.jsonl import result_from_dict

    data = json.loads((Path(__file__).parent / "fixtures" / "open_palm_folded_thumb.json").read_text(encoding="utf-8"))
    result = result_from_dict(data)
    features = compute_features(result.hands[0], result.frame_size)
    assert features.pinch["index"] < PoseConfig().pinch_on  # close enough to fool a distance-only rule
    assert PoseClassifier(PoseConfig()).classify(features) is Pose.OPEN_PALM


def test_a_real_held_pinch_stays_one_click():
    """Real session: the strict start guards broke this 2.5 s pinch 18 times; it came out as 2 clicks."""
    from pathlib import Path

    from horizonx.config import Config
    from horizonx.core.events import EventBus
    from horizonx.core.types import IntentKind
    from horizonx.engine import Engine
    from horizonx.outputs import LogSink, Router
    from horizonx.recording.jsonl import read_jsonl

    cfg = Config()
    cfg.engagement.required = False
    engine = Engine(cfg, Router([LogSink()]), EventBus())
    presses = 0
    for result in read_jsonl(Path(__file__).parent / "fixtures" / "pinch_hold_real.jsonl"):
        presses += sum(1 for i in engine.step(result) if i.kind is IntentKind.BUTTON_DOWN)
    assert presses == 1
