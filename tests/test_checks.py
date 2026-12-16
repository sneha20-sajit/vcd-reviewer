
from vcdreviewer.checks import count_glitches


def test_pulses_shorter_than_threshold_are_glitches():
    changes = [
        (0, "0"),
        (2, "1"),
        (4, "0"),
        (8, "1"),
    ]
    assert count_glitches(changes, 5) == 3


def test_pulse_equal_to_threshold_is_not_glitch():
    changes = [
        (0, "0"),
        (5, "1"),
    ]
    assert count_glitches(changes, 5) == 0


def test_pulse_longer_than_threshold_is_not_glitch():
    changes = [
        (0, "0"),
        (7, "1"),
    ]
    assert count_glitches(changes, 5) == 0
