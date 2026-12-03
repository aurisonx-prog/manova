import pytest

from horizonx.config import ConfigError, EngagementConfig
from horizonx.core.types import Command, Direction, GestureEvent, GestureType, Pose
from horizonx.gestures.bindings import BindingEngine, parse_bindings
from horizonx.gestures.recognizer import HandState
from horizonx.interaction.engagement import Engagement


def state(pose, t, since=0.0, instance=1, present=True):
    return HandState(t=t, present=present, visible=present, pose=pose, pose_since=since, pose_instance=instance)


@pytest.mark.parametrize(
    "bad",
    [
        {"tap": "select"},
        {"wave:pinch": "select"},
        {"tap:banana": "select"},
        {"tap:pinch": "explode"},
        {"hold:fist": {"command": "back", "delay": 1}},
        {"swipe:north": "up"},
        {"repeat:thumb_up": {"command": "volume_up", "every": 0}},
        {"hold:fist": 42},
    ],
)
def test_invalid_bindings_are_rejected(bad):
    with pytest.raises(ConfigError):
        parse_bindings(bad)


def test_event_bindings():
    engine = BindingEngine(parse_bindings({"tap:pinch": "select", "swipe:left": "left", "start:victory": "play_pause"}))
    events = [
        GestureEvent(GestureType.TAP, 1.0, pose=Pose.PINCH),
        GestureEvent(GestureType.SWIPE, 1.0, pose=Pose.OPEN_PALM, direction=Direction.LEFT),
        GestureEvent(GestureType.POSE_START, 1.0, pose=Pose.VICTORY),
    ]
    assert engine.update(state(Pose.VICTORY, 1.0), events) == [
        (Command.SELECT, False),
        (Command.LEFT, False),
        (Command.PLAY_PAUSE, False),
    ]


def test_hold_fires_once_per_pose_instance():
    engine = BindingEngine(parse_bindings({"hold:fist": {"command": "back", "after": 0.5}}))
    fired = [engine.update(state(Pose.FIST, i / 10), []) for i in range(12)]
    assert sum(len(f) for f in fired) == 1
    assert engine.update(state(Pose.FIST, 2.0, since=1.4, instance=2), []) == [(Command.BACK, False)]


def test_repeat_fires_every_period_while_held():
    engine = BindingEngine(parse_bindings({"repeat:thumb_up": {"command": "volume_up", "after": 0.4, "every": 0.25}}))
    times, flags = [], []
    for i in range(151):
        t = i / 100
        for command, repeat in engine.update(state(Pose.THUMB_UP, t), []):
            assert command is Command.VOLUME_UP
            times.append(t)
            flags.append(repeat)
    assert len(times) == 5  # 0.40, 0.65, 0.90, 1.15, 1.40
    assert flags == [False, True, True, True, True]
    assert all(0.24 <= b - a <= 0.27 for a, b in zip(times, times[1:]))


def test_the_pose_used_to_engage_triggers_nothing():
    engine = BindingEngine(parse_bindings({"hold:open_palm": "home"}))
    assert engine.update(state(Pose.OPEN_PALM, 2.0, instance=3), [], consumed_instance=3) == []
    assert engine.update(state(Pose.OPEN_PALM, 2.0, instance=4), [], consumed_instance=3) == [(Command.HOME, False)]


def test_engagement_requires_a_deliberate_palm_hold_and_times_out():
    engagement = Engagement(EngagementConfig(hold_s=0.6, timeout_s=2.0))
    assert engagement.update(state(Pose.FIST, 1.0)) is None and not engagement.engaged
    assert engagement.update(state(Pose.OPEN_PALM, 1.5, since=1.0, instance=2)) is None
    assert engagement.update(state(Pose.OPEN_PALM, 1.7, since=1.0, instance=2)) == "engaged"
    assert engagement.consumed_instance == 2
    assert engagement.update(HandState(t=3.0)) is None  # hand gone for 1.3 s
    assert engagement.update(HandState(t=3.8)) == "disengaged"  # gone for 2.1 s


def test_engagement_can_be_disabled():
    assert Engagement(EngagementConfig(required=False)).engaged
