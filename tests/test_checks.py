from vcdreviewer.checks import (
    rising_edges,
    new_signal_stats,
    update_signal_stats,
)


def test_initial_value_is_not_a_rising_edge():
    changes = [
        (0, "1"),
        (10, "0"),
        (20, "1"),
    ]

    result = rising_edges(changes)

    assert result == [20]


def get_glitch_count(duration, limit=5):
    stats = new_signal_stats()

    update_signal_stats(stats, 0, "0", limit)
    update_signal_stats(stats, duration, "1", limit)

    return stats["glitch_count"]


def test_pulse_shorter_than_threshold_is_glitch():
    assert get_glitch_count(4) == 1


def test_pulse_equal_to_threshold_is_not_glitch():
    assert get_glitch_count(5) == 0


def test_pulse_longer_than_threshold_is_not_glitch():
    assert get_glitch_count(6) == 0