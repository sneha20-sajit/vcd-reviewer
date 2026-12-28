from decimal import Decimal

from vcdreviewer.diff import _compare_events, _match_signals


class FakeSpool:
    def __init__(self, events):
        self.events = events
        self.index = 0

    def rewind(self):
        self.index = 0

    def next_event(self):
        if self.index >= len(self.events):
            return None

        event = self.events[self.index]
        self.index += 1
        return event


def waveform(events, timescale):
    return {
        "spool": FakeSpool(events),
        "timescale": Decimal(timescale),
    }


def event(name, tick, value):
    return {
        "name": name,
        "tick": tick,
        "value": value,
    }


def test_matching_signals_and_structural_changes():
    baseline = {
        "top.clk": {"width": 1},
        "top.data": {"width": 8},
        "top.old": {"width": 1},
    }

    target = {
        "top.clk": {"width": 1},
        "top.data": {"width": 16},
        "top.new": {"width": 1},
    }

    result = _match_signals(baseline, target)

    assert result["matched_signals"] == ["top.clk"]
    assert result["added_signals"] == ["top.new"]
    assert result["removed_signals"] == ["top.old"]
    assert result["width_mismatches"] == [
        {
            "name": "top.data",
            "baseline_width": 8,
            "target_width": 16,
        }
    ]


def test_equal_waveforms_have_no_mismatches():
    baseline = waveform(
        [event("top.clk", 0, "0"), event("top.clk", 5, "1")],
        "1e-9",
    )
    target = waveform(
        [event("top.clk", 0, "0"), event("top.clk", 5, "1")],
        "1e-9",
    )

    result = _compare_events(baseline, target, ["top.clk"])

    assert result["mismatch_count"] == 0
    assert result["mismatch_timestamps"] == 0
    assert result["first_divergence"] is None
    assert result["toggle_difference"] == 0


def test_different_timescales_are_aligned():
    baseline = waveform(
        [event("top.clk", 0, "0"), event("top.clk", 2, "1")],
        "1e-9",
    )
    target = waveform(
        [event("top.clk", 0, "0"), event("top.clk", 2000, "1")],
        "1e-12",
    )

    result = _compare_events(baseline, target, ["top.clk"])

    assert result["mismatch_count"] == 0
    assert result["first_divergence"] is None


def test_persistent_mismatch_is_counted_at_later_timestamps():
    baseline = waveform(
        [
            event("top.clk", 0, "0"),
            event("top.clk", 5, "1"),
            event("top.clk", 10, "1"),
        ],
        "1e-9",
    )
    target = waveform(
        [
            event("top.clk", 0, "0"),
            event("top.clk", 5, "0"),
            event("top.clk", 10, "0"),
        ],
        "1e-9",
    )

    result = _compare_events(baseline, target, ["top.clk"])

    assert result["first_divergence"] == Decimal("5E-9")
    assert result["mismatch_timestamps"] == 2
    assert result["mismatch_count"] == 2


def test_persistent_mismatch_is_counted_until_signals_match():
    baseline = waveform(
        [
            event("top.clk", 0, "0"),
            event("top.clk", 5, "1"),
            event("top.clk", 10, "1"),
            event("top.clk", 15, "1"),
        ],
        "1e-9",
    )
    target = waveform(
        [
            event("top.clk", 0, "0"),
            event("top.clk", 5, "0"),
            event("top.clk", 10, "0"),
            event("top.clk", 15, "1"),
        ],
        "1e-9",
    )

    result = _compare_events(baseline, target, ["top.clk"])

    assert result["first_divergence"] == Decimal("5E-9")
    assert result["mismatch_timestamps"] == 2
    assert result["mismatch_count"] == 2


def test_toggle_counts_and_difference():
    baseline = waveform(
        [
            event("top.clk", 0, "0"),
            event("top.clk", 5, "1"),
        ],
        "1e-9",
    )
    target = waveform(
        [
            event("top.clk", 0, "0"),
            event("top.clk", 5, "1"),
            event("top.clk", 10, "0"),
        ],
        "1e-9",
    )

    result = _compare_events(baseline, target, ["top.clk"])

    assert result["baseline_toggle_count"] == 2
    assert result["target_toggle_count"] == 3
    assert result["toggle_difference"] == 1
    assert result["per_signal"]["top.clk"]["toggle_difference"] == 1