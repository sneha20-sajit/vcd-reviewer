"""Building and printing the report."""

import csv
import io
import json


def find_clock(signals, wanted):
    """Find the clock: the signal called `wanted`, or one named clk/clock."""
    for sig in signals.values():
        if sig["width"] != 1:
            continue
        short_name = sig["name"].split(".")[-1].lower()
        if wanted and short_name == wanted.lower():
            return sig
        if not wanted and short_name in ("clk", "clock"):
            return sig
    return None


def format_freq(hz):
    """Turn 100000000.0 into '100 MHz'."""
    if hz >= 1e9:
        return f"{hz / 1e9:g} GHz"
    if hz >= 1e6:
        return f"{hz / 1e6:g} MHz"
    if hz >= 1e3:
        return f"{hz / 1e3:g} kHz"
    return f"{hz:g} Hz"


def build_report(path, signals, timescale, end_time, clock_name=None, glitch_limit=0):
    """Collect waveform metrics and warnings into a format-agnostic dictionary."""
    clock = find_clock(signals, clock_name)
    total_changes = 0
    warnings = 0
    signal_rows = []
    glitches_list = []

    for sig in signals.values():
        stats = sig["stats"]
        toggles = stats["toggle_count"]
        total_changes += toggles
        notes = []
        sig_warnings = []

        is_clock = sig is clock
        clock_details = None
        if is_clock:
            edge_count = stats["rising_edge_count"]
            notes.append(f"{edge_count} rising edges")
            freq_hz = None
            freq_display = None
            if edge_count >= 2:
                period = (
                    (stats["last_rising_edge"] - stats["first_rising_edge"])
                    / (edge_count - 1)
                    * timescale
                )
                if period > 0:
                    freq_hz = 1 / period
                    freq_display = format_freq(freq_hz)
                    notes.append(freq_display)
            clock_details = {
                "rising_edges": edge_count,
                "frequency_hz": freq_hz,
                "frequency": freq_display,
            }

        stuck_xz = bool(stats["has_changes"] and stats["all_unknown"])
        if stuck_xz:
            notes.append("WARNING: stuck at X/Z")
            sig_warnings.append("stuck at X/Z")
            warnings += 1

        glitch_count = 0
        if glitch_limit > 0 and sig["width"] == 1:
            glitch_count = stats["glitch_count"]
            if glitch_count > 0:
                notes.append(f"WARNING: {glitch_count} glitch(es)")
                sig_warnings.append(f"{glitch_count} glitch(es)")
                warnings += glitch_count
                glitches_list.append(
                    {
                        "signal": sig["name"],
                        "count": glitch_count,
                        "limit": glitch_limit,
                    }
                )

        if sig_warnings:
            status = "; ".join(sig_warnings)
        elif is_clock:
            status = "clock"
        else:
            status = "ok"

        signal_rows.append(
            {
                "name": sig["name"],
                "width": sig["width"],
                "toggles": toggles,
                "is_clock": is_clock,
                "clock": clock_details,
                "stuck_xz": stuck_xz,
                "glitches": glitch_count,
                "warnings": sig_warnings,
                "notes": notes,
                "status": status,
            }
        )

    return {
        "metadata": {
            "file": str(path),
            "timescale": timescale,
            "duration": end_time,
            "clock_signal": clock["name"] if clock else None,
            "glitch_limit": glitch_limit,
            "signal_count": len(signals),
            "total_changes": total_changes,
            "warning_count": warnings,
        },
        "signals": signal_rows,
        "glitches": glitches_list,
    }


def format_text_report(report):
    """Render the standard aligned plain-text report."""
    meta = report["metadata"]
    signals = report["signals"]
    signal_width = (
        max(22, max((len(sig["name"]) for sig in signals), default=0)) + 2
    )

    lines = [
        f"File: {meta['file']}   Duration: {meta['duration']} time units",
        "",
        f"{'Signal':<{signal_width}}{'Width':<7}{'Toggles':<9}Notes",
    ]
    for sig in signals:
        lines.append(
            f"{sig['name']:<{signal_width}}"
            f"{sig['width']:<7}"
            f"{sig['toggles']:<9}"
            f"{', '.join(sig['notes'])}"
        )
    lines.append("")
    lines.append(
        f"Summary: {meta['signal_count']} signals, "
        f"{meta['total_changes']} value changes, "
        f"{meta['warning_count']} warning(s)"
    )
    return "\n".join(lines)


def format_json_report(report):
    """Serialize the report dictionary as formatted JSON."""
    return json.dumps(report, indent=2)


def format_csv_report(report):
    """Serialize per-signal metrics as CSV rows."""
    buffer = io.StringIO()
    fieldnames = ["signal", "width", "toggles", "glitch", "status"]
    writer = csv.DictWriter(buffer, fieldnames=fieldnames, lineterminator="\n")
    writer.writeheader()
    for sig in report["signals"]:
        writer.writerow(
            {
                "signal": sig["name"],
                "width": sig["width"],
                "toggles": sig["toggles"],
                "glitch": sig["glitches"],
                "status": sig["status"],
            }
        )
    return buffer.getvalue()


def format_report(path, signals, timescale, end_time, clock_name=None,
                  glitch_limit=0, fmt="text"):
    """Build and serialize a report in 'text', 'json', or 'csv' format."""
    report = build_report(
        path, signals, timescale, end_time,
        clock_name=clock_name, glitch_limit=glitch_limit,
    )
    if fmt == "json":
        return format_json_report(report)
    if fmt == "csv":
        return format_csv_report(report)
    if fmt == "text":
        return format_text_report(report)
    raise ValueError(f"Unsupported format: {fmt}")


def print_report(path, signals, timescale, end_time, clock_name=None, glitch_limit=0):
    """Print one line per signal, then a summary line."""
    print(
        format_report(
            path, signals, timescale, end_time,
            clock_name=clock_name, glitch_limit=glitch_limit, fmt="text",
        )
    )
