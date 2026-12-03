from horizonx.config import RecognizerConfig
from horizonx.core.types import Direction, GestureType, Pose
from horizonx.gestures.features import HandFeatures
from horizonx.gestures.recognizer import GestureRecognizer

FPS = 30.0


def features(x, y, size=0.25):
    return HandFeatures(reach={}, bend={}, thumb_out=0.0, thumb_dir=(0.0, 0.0), pinch={}, pinch_base={}, palm=(x, y), hand_size=size)


def run(script):
    """script: (pose, frames, x, y) tuples, or (pose, frames, (x0, y0), (x1, y1)) for a move."""
    recognizer = GestureRecognizer(RecognizerConfig())
    events, t = [], 0.0
    for pose, n, start, end in script:
        for i in range(n):
            a = i / max(n - 1, 1)
            x, y = start[0] + a * (end[0] - start[0]), start[1] + a * (end[1] - start[1])
            hand = None if pose is Pose.NONE else features(x, y)
            _, new = recognizer.update(t, pose, hand, 4 / 3)
            events += new
            t += 1 / FPS
    return recognizer, events


def still(pose, n, x=0.5, y=0.5):
    return (pose, n, (x, y), (x, y))


def of(events, kind):
    return [e for e in events if e.type is kind]


def test_short_flicker_is_debounced():
    _, events = run([still(Pose.OPEN_PALM, 10), still(Pose.FIST, 1), still(Pose.OPEN_PALM, 10)])
    assert [e.pose for e in of(events, GestureType.POSE_START)] == [Pose.OPEN_PALM]


def test_quick_pinch_is_a_tap_and_long_pinch_is_not():
    _, events = run([
        still(Pose.OPEN_PALM, 10), still(Pose.PINCH, 6), still(Pose.OPEN_PALM, 6),
        still(Pose.PINCH, 30), still(Pose.OPEN_PALM, 6),
    ])
    assert [e.pose for e in of(events, GestureType.TAP) if e.pose is Pose.PINCH] == [Pose.PINCH]


def test_pinch_that_travels_is_not_a_tap():
    _, events = run([still(Pose.OPEN_PALM, 10), (Pose.PINCH, 8, (0.5, 0.5), (0.8, 0.5)), still(Pose.OPEN_PALM, 6, 0.8)])
    assert [e for e in of(events, GestureType.TAP) if e.pose is Pose.PINCH] == []


def test_short_dropout_keeps_the_pose():
    recognizer, events = run([still(Pose.OPEN_PALM, 10), still(Pose.NONE, 3), still(Pose.OPEN_PALM, 10)])
    assert len(of(events, GestureType.POSE_START)) == 1
    assert of(events, GestureType.HAND_LOST) == []
    assert recognizer.state.pose is Pose.OPEN_PALM


def test_hand_lost_after_the_grace_period():
    recognizer, events = run([still(Pose.OPEN_PALM, 10), still(Pose.NONE, 15)])
    assert len(of(events, GestureType.HAND_LOST)) == 1
    assert [e.pose for e in of(events, GestureType.POSE_END)] == [Pose.OPEN_PALM]
    assert recognizer.state.pose is Pose.NONE and not recognizer.state.present


def test_swipe_is_detected_and_the_return_stroke_ignored():
    _, events = run([
        still(Pose.OPEN_PALM, 15, 0.75),
        (Pose.OPEN_PALM, 6, (0.75, 0.5), (0.20, 0.5)),
        still(Pose.OPEN_PALM, 10, 0.20),
        (Pose.OPEN_PALM, 6, (0.20, 0.5), (0.75, 0.5)),  # quick return
        still(Pose.OPEN_PALM, 10, 0.75),
    ])
    assert [e.direction for e in of(events, GestureType.SWIPE)] == [Direction.LEFT]


def test_two_swipes_in_the_same_direction():
    _, events = run([
        still(Pose.OPEN_PALM, 15, 0.75),
        (Pose.OPEN_PALM, 6, (0.75, 0.5), (0.20, 0.5)),
        (Pose.OPEN_PALM, 30, (0.20, 0.5), (0.75, 0.5)),  # slow repositioning: not a swipe
        (Pose.OPEN_PALM, 6, (0.75, 0.5), (0.20, 0.5)),
        still(Pose.OPEN_PALM, 10, 0.20),
    ])
    assert [e.direction for e in of(events, GestureType.SWIPE)] == [Direction.LEFT, Direction.LEFT]


def test_vertical_swipe():
    _, events = run([still(Pose.OPEN_PALM, 15, 0.5, 0.85), (Pose.OPEN_PALM, 6, (0.5, 0.85), (0.5, 0.15)), still(Pose.OPEN_PALM, 8, 0.5, 0.15)])
    assert [e.direction for e in of(events, GestureType.SWIPE)] == [Direction.UP]


def test_swipes_only_with_the_configured_pose():
    _, events = run([still(Pose.FIST, 15, 0.75), (Pose.FIST, 6, (0.75, 0.5), (0.20, 0.5)), still(Pose.FIST, 8, 0.20)])
    assert of(events, GestureType.SWIPE) == []
