
"""Streaming comparison of two VCD waveform files."""

from decimal import Decimal
import json
import tempfile
import csv
import io

from vcdreviewer.parser import read_vcd


def _seconds_per_tick(timescale):
    """Convert the parser's timescale to an exact decimal value."""
    return Decimal(str(timescale))


class _EventSpool:
    """Store value changes on disk instead of retaining waveform history."""

    def __init__(self):
        self.file = tempfile.TemporaryFile(mode="w+t", encoding="utf-8")

    def write(self, name, width, tick, value, real):
        event = {
            "name": name,
            "width": width,
            "tick": tick,
            "value": value,
            "real": real,
        }
        self.file.write(json.dumps(event) + "\n")

    def rewind(self):
        self.file.seek(0)

    def next_event(self):
        line = self.file.readline()
        if not line:
            return None
        return json.loads(line)

    def close(self):
        self.file.close()

def _read_waveform(path, mode="strict", on_diagnostic=None):
    """Parse a VCD file and spool its value changes to disk."""
    spool = _EventSpool()
    metadata = {}

    def collect(name, width, tick, value, real):
        spool.write(name, width, tick, value, real)

    def declare(name, width, real):
        metadata[name] = {
            "width": width,
            "real": real,
        }

    try:
        signals, timescale, end_time = read_vcd(
            path,
            mode=mode,
            on_diagnostic=on_diagnostic,
            on_value_change=collect,
            on_signal_decl=declare,
        )
        spool.rewind()
        return {
            "signals": metadata,
            "timescale": _seconds_per_tick(timescale),
            "end_time": end_time,
            "spool": spool,
        }
    except Exception:
        spool.close()
        raise


def _match_signals(baseline, target):
    """Match signals by hierarchical name and identify structural changes."""
    baseline_names = set(baseline)
    target_names = set(target)

    common_names = baseline_names & target_names

    matched = []
    width_mismatches = []

    for name in sorted(common_names):
        old_width = baseline[name]["width"]
        new_width = target[name]["width"]

        if old_width == new_width:
            matched.append(name)
        else:
            width_mismatches.append({
                "name": name,
                "baseline_width": old_width,
                "target_width": new_width,
            })

    return {
        "matched_signals": matched,
        "added_signals": sorted(target_names - baseline_names),
        "removed_signals": sorted(baseline_names - target_names),
        "width_mismatches": width_mismatches,
    }


def _next_physical_event(waveform):
    """Read the next event and convert its timestamp to seconds."""
    event = waveform["spool"].next_event()

    if event is None:
        return None

    event["time"] = (
        Decimal(event["tick"]) * waveform["timescale"]
    )

    return event



def _compare_events(baseline, target, matched_names):
    """Compare sorted event streams using bounded memory.

    mismatch_count counts per-signal mismatches at each distinct
    physical timestamp, including mismatches that persist.
    """
    baseline["spool"].rewind()
    target["spool"].rewind()

    old_event = _next_physical_event(baseline)
    new_event = _next_physical_event(target)

    old_values = {}
    new_values = {}

    old_toggles = {name: 0 for name in matched_names}
    new_toggles = {name: 0 for name in matched_names}

    mismatched = set()
    mismatch_count = 0
    mismatch_timestamps = 0
    first_divergence = None

    while old_event is not None or new_event is not None:
        if new_event is None:
            current_time = old_event["time"]
        elif old_event is None:
            current_time = new_event["time"]
        else:
            current_time = min(old_event["time"], new_event["time"])

        changed_names = set()

        while (old_event is not None
               and old_event["time"] == current_time):
            name = old_event["name"]
            value = old_event["value"]

            if name in old_toggles:
                previous = old_values.get(name)

                if previous is None or previous != value:
                    old_toggles[name] += 1

                old_values[name] = value
                changed_names.add(name)

            old_event = _next_physical_event(baseline)

        while (new_event is not None
               and new_event["time"] == current_time):
            name = new_event["name"]
            value = new_event["value"]

            if name in new_toggles:
                previous = new_values.get(name)

                if previous is None or previous != value:
                    new_toggles[name] += 1

                new_values[name] = value
                changed_names.add(name)

            new_event = _next_physical_event(target)

        # Update mismatch status for signals changed at this timestamp.
        for name in changed_names:
            if name not in old_values or name not in new_values:
                mismatched.discard(name)
            elif old_values[name] != new_values[name]:
                mismatched.add(name)
            else:
                mismatched.discard(name)

        # Persistent mismatches remain counted at subsequent timestamps.
        if mismatched:
            mismatch_count += len(mismatched)
            mismatch_timestamps += 1

            if first_divergence is None:
                first_divergence = current_time

    per_signal = {}

    for name in matched_names:
        per_signal[name] = {
            "baseline_toggles": old_toggles[name],
            "target_toggles": new_toggles[name],
            "toggle_difference": (
                new_toggles[name] - old_toggles[name]
            ),
        }

    return {
        "mismatch_count": mismatch_count,
        "mismatch_timestamps": mismatch_timestamps,
        "first_divergence": first_divergence,
        "baseline_toggle_count": sum(old_toggles.values()),
        "target_toggle_count": sum(new_toggles.values()),
        "toggle_difference": (
            sum(new_toggles.values()) - sum(old_toggles.values())
        ),
        "per_signal": per_signal,
    }



def compare_vcd(baseline_path, target_path, mode="strict",
                on_diagnostic=None):
    """Compare two VCD files and return a structured report."""
    baseline = None
    target = None

    def baseline_diagnostic(item):
        if on_diagnostic:
            on_diagnostic(f"baseline: {item}")

    def target_diagnostic(item):
        if on_diagnostic:
            on_diagnostic(f"target: {item}")

    try:
        baseline = _read_waveform(
            baseline_path, mode, baseline_diagnostic
        )
        target = _read_waveform(
            target_path, mode, target_diagnostic
        )

        structure = _match_signals(
            baseline["signals"],
            target["signals"],
        )

        comparison = _compare_events(
            baseline,
            target,
            structure["matched_signals"],
        )

        has_differences = bool(
            structure["added_signals"]
            or structure["removed_signals"]
            or structure["width_mismatches"]
            or comparison["mismatch_count"]
        )

        return {
            "baseline": str(baseline_path),
            "target": str(target_path),
            **structure,
            **comparison,
            "has_differences": has_differences,
        }
    finally:
        if baseline is not None:
            baseline["spool"].close()
        if target is not None:
            target["spool"].close()


def format_diff_text(report):
    """Format a comparison report as readable text."""
    lines = [
        "VCD COMPARISON REPORT",
        "=" * 50,
        f"Baseline: {report['baseline']}",
        f"Target:   {report['target']}",
        "",
        f"Matched signals: {len(report['matched_signals'])}",
        f"Added signals: {len(report['added_signals'])}",
        f"Removed signals: {len(report['removed_signals'])}",
        f"Width mismatches: {len(report['width_mismatches'])}",
        "",
        f"Mismatch count: {report['mismatch_count']}",
        f"Mismatch timestamps: {report['mismatch_timestamps']}",
    ]

    divergence = report["first_divergence"]
    if divergence is None:
        lines.append("First divergence: None")
    else:
        lines.append(f"First divergence: {divergence} seconds")

    lines.extend([
        "",
        f"Baseline toggles: {report['baseline_toggle_count']}",
        f"Target toggles: {report['target_toggle_count']}",
        f"Toggle difference: {report['toggle_difference']}",
    ])

    if report["added_signals"]:
        lines.extend(["", "Added signals:"])
        lines.extend(f"  + {name}" for name in report["added_signals"])

    if report["removed_signals"]:
        lines.extend(["", "Removed signals:"])
        lines.extend(f"  - {name}" for name in report["removed_signals"])

    if report["width_mismatches"]:
        lines.extend(["", "Width mismatches:"])
        for item in report["width_mismatches"]:
            lines.append(
                f"  {item['name']}: "
                f"{item['baseline_width']} -> "
                f"{item['target_width']} bits"
            )

    lines.extend(["", "Per-signal toggle comparison:"])
    for name, values in sorted(report["per_signal"].items()):
        lines.append(
            f"  {name}: baseline={values['baseline_toggles']}, "
            f"target={values['target_toggles']}, "
            f"difference={values['toggle_difference']}"
        )

    lines.extend([
        "",
        "RESULT: " + (
            "DIFFERENCES FOUND" if report["has_differences"]
            else "IDENTICAL"
        ),
    ])

    return "\n".join(lines)


def format_diff_json(report):
    """Format a comparison report as JSON."""
    data = dict(report)

    if data["first_divergence"] is not None:
        data["first_divergence"] = str(data["first_divergence"])

    return json.dumps(data, indent=2)


def format_diff_csv(report):
    """Format a comparison report as CSV."""
    output = io.StringIO(newline="")
    writer = csv.writer(output)

    writer.writerow(["section", "name", "baseline", "target", "difference"])

    summary = [
        ("baseline", report["baseline"]),
        ("target", report["target"]),
        ("matched_signals", len(report["matched_signals"])),
        ("added_signals", len(report["added_signals"])),
        ("removed_signals", len(report["removed_signals"])),
        ("width_mismatches", len(report["width_mismatches"])),
        ("mismatch_count", report["mismatch_count"]),
        ("mismatch_timestamps", report["mismatch_timestamps"]),
        ("first_divergence_seconds", report["first_divergence"]),
        ("baseline_toggle_count", report["baseline_toggle_count"]),
        ("target_toggle_count", report["target_toggle_count"]),
        ("toggle_difference", report["toggle_difference"]),
        ("has_differences", report["has_differences"]),
    ]

    for name, value in summary:
        writer.writerow(["summary", name, value, "", ""])

    for name in report["added_signals"]:
        writer.writerow(["added", name, "", "", ""])

    for name in report["removed_signals"]:
        writer.writerow(["removed", name, "", "", ""])

    for item in report["width_mismatches"]:
        writer.writerow([
            "width_mismatch",
            item["name"],
            item["baseline_width"],
            item["target_width"],
            item["target_width"] - item["baseline_width"],
        ])

    for name, values in sorted(report["per_signal"].items()):
        writer.writerow([
            "signal",
            name,
            values["baseline_toggles"],
            values["target_toggles"],
            values["toggle_difference"],
        ])

    return output.getvalue()


def render_diff_report(report, fmt="text"):
    """Render a comparison report in the requested format."""
    formatters = {
        "text": format_diff_text,
        "json": format_diff_json,
        "csv": format_diff_csv,
    }

    try:
        formatter = formatters[fmt]
    except KeyError:
        raise ValueError(f"unsupported comparison format: {fmt}")

    return formatter(report)
