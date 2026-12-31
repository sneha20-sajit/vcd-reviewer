"""Clock sampling, four-state expressions and the assertion CLI."""

import csv
import io
import json
from pathlib import Path
import subprocess
import sys

import pytest

from vcdreviewer.assertions import AssertionSuite, rule_specs
from vcdreviewer.cli import build_parser
from vcdreviewer.expressions import Expression
from vcdreviewer.parser import read_vcd


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "protocol.vcd"
HEADER = """$timescale 1ns $end
$scope module tb $end
$var wire 1 c clk $end
$var wire 1 r req $end
$var wire 1 a ack $end
$var wire 1 n rst_n $end
$var wire 4 d data [7:4] $end
$upscope $end
$enddefinitions $end
#0 0c 0r 0a 1n b0 d
"""


def trace(tmp_path, values):
    path = tmp_path / "test.vcd"
    path.write_text(HEADER + values + "\n")
    return path


def run(path, *args):
    return subprocess.run(
        [sys.executable, str(ROOT / "vcd-reviewer.py"), "-l", str(path), *args],
        capture_output=True, text=True,
    )


def results(path, *args):
    result = run(path, *args, "-f", "json")
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)["assertions"]


@pytest.mark.parametrize("text, expected", [
    ("!0 && 1 || 0", "1"),
    ("(4'b1010 & 4'hc) == 8", "1"),
    ("0x10 ^ 4'b1100 | 1", "11101"),
    ("0xAA == 8'hAA", "1"),
    ("4'd15 >= 15 && 8 <= 9 && 1 < 2 && 3 > 2", "1"),
    ("4'b1x0z === 4'b1X0Z", "1"),
    ("1'bx !== 1'bz", "1"),
    ("1'bx != 1", "x"),
    ("1'bz == 1'bz", "x"),
    ("!1'bx", "x"),
    ("1'bx && 0", "0"),
    ("1'bz || 1", "1"),
    ("4'bzx11 & 4'b0011", "0011"),
    ("$onehot(4'b0100)", "1"),
    ("$onehot(4'b0000)", "0"),
    ("$onehot0(4'b0000)", "1"),
    ("$onehot0(4'b1100)", "0"),
    ("$onehot0(4'b00x0)", "x"),
    ("$isunknown(4'b00z0)", "1"),
])
def test_four_state_expressions(text, expected):
    assert Expression(text, None).consequent({}) == expected


def test_example_reports_first_failure_and_overlapping_triggers():
    stall, req = results(EXAMPLE, "--protocol", "valid-ready", "--protocol", "req-ack")
    assert (stall["evaluations"], stall["triggers"], stall["passed"], stall["failed"]) == (5, 2, 1, 1)
    first = stall["first_failure"]
    assert (first["time"], first["cycle"], first["trigger_time"]) == (25, 3, 15)
    assert first["signals"]["data"] == "11110000"
    assert req["first_failure"]["time"] == 35
    assert req["failed"] == 2 and not req["incomplete"]


def test_inline_helpers_history_slices_and_exact_delays():
    rise, fall, past, stall = results(
        EXAMPLE, "--assert", "$rose(req) |-> ##2 $fell(req)",
        "--assert", "$fell(req) |-> $past(tb.data[7:4], 2) == 4'hA",
        "--assert", "$rose(ready) |-> $past(data[0]) == 0",
        "--assert", "valid && !ready |=> valid && $stable(data)",
    )
    for row in (rise, fall, past):
        assert row["triggers"] == row["passed"] == 1
    assert stall["failed"] == 1


def test_settled_values_including_repeated_timestamps(tmp_path):
    path = trace(tmp_path, "#1 1c 1r #1 1a #2 0c #3 0a 1c 0c #4 1a 1c")
    row, = results(path, "--assert", "req |-> ack")
    assert row["evaluations"] == row["passed"] == 2
    assert not row["failed"]


def test_combinational_checks_use_each_timestamp_and_declared_ranges(tmp_path):
    path = trace(tmp_path, "#1 b1001 d #1 b1000 d #2 bx d")
    first, second = results(path, "--assert", "always tb.data[7:6] != 1",
                            "--assert", "$isunknown(data) || data[4] == 0")
    assert first["evaluations"] == 3
    assert first["first_failure"]["time"] == 2
    assert second["passed"] == 3


def test_overlapping_windows_share_earliest_match_and_do_not_retrigger(tmp_path):
    path = trace(tmp_path, "#1 1r 1c #2 0c #3 1c #4 0c #5 0r 1a 1c")
    bounded, delayed = results(path, "--assert", "req |-> ##[1:2] ack",
                               "--assert", "req |=> ##1 ack")
    assert bounded["passed"] == 2 and not bounded["failed"]
    assert delayed["passed"] == delayed["incomplete"] == delayed["failed"] == 1
    assert delayed["first_failure"]["trigger_time"] == 3


def test_asynchronous_reset_cancels_pending_and_clears_history(tmp_path):
    path = trace(tmp_path, "#1 1r 1c #2 0c 0n #3 1n 0r #4 1c")
    rule, history = results(path, "--reset", "rst_n", "--reset-active", "low",
                            "--assert", "req |=> ack", "--assert", "$isunknown($past(req))")
    assert rule["cancelled"] == 1 and rule["failed"] == 0
    assert history["passed"] == 2


def test_vacuity_and_window_end(tmp_path):
    path = trace(tmp_path, "#1 1r 1c #2 0c #3 1a 1c")
    row, vacuous = results(path, "--from", "1", "--to", "2",
                           "--assert", "req |=> ack", "--assert", "ack |-> req")
    assert row["incomplete"] == 1
    assert row["first_failure"]["time"] == 2
    assert row["first_failure"]["reason"] == "incomplete"
    assert vacuous["vacuous"] and not vacuous["triggers"]


def test_json_rules_and_independent_clock_domains(tmp_path):
    path = trace(tmp_path, "#1 1r 1c #2 0c #3 0r 1a 1c #4 0c")
    suite = tmp_path / "rules.json"
    suite.write_text(json.dumps({"rules": [
        {"name": "fall", "edge": "negedge", "severity": "warning",
         "bindings": {"ok": "tb.ack"}, "assert": "ok", "reset": "req"},
        {"name": "other", "clock": "tb.req", "assert": "ack"},
    ]}))
    fall, other = results(path, "--rules", str(suite))
    assert fall["name"] == "fall" and fall["severity"] == "warning"
    assert fall["evaluations"] == fall["passed"] == 1
    assert other["evaluations"] == 1 and other["first_failure"]["time"] == 1


def test_protocol_remapping_and_csv_output(tmp_path):
    out = tmp_path / "out.csv"
    result = run(EXAMPLE, "--protocol", "req-ack", "--bind", "req=tb.valid,ack=tb.ready",
                 "-f", "csv", "--fail-on-violation", "-o", str(out))
    assert result.returncode == 1 and not result.stdout
    rows = list(csv.DictReader(io.StringIO(out.read_text())))
    assert all(row["row_type"] == "signal" for row in rows[:-1])
    row = rows[-1]
    assert row["row_type"] == "assertion" and row["reason"] == "incomplete"
    assert json.loads(row["snapshot"])["ack"] == "0"


def test_csv_keeps_clock_cycles_and_assertion_deadlines(tmp_path):
    path = trace(tmp_path, "#1 1r 1c #2 0r 0c #9 1c #10 0c #18 1c #19 0c #30 1c")
    result = run(path, "--period", "10", "--tolerance", "1", "--toggle-coverage",
                 "--protocol", "req-ack", "--fail-on-violation", "-f", "csv")
    assert result.returncode == 1, result.stderr
    rows = list(csv.DictReader(io.StringIO(result.stdout)))
    clock = next(row for row in rows if row["signal"] == "tb.clk")
    assert clock["row_type"] == "signal" and clock["covered_bits"] == "1"
    assert clock["short_cycles"] == clock["normal_cycles"] == clock["long_cycles"] == "1"
    rule, = (row for row in rows if row["row_type"] == "assertion")
    assert (rule["failed"], rule["first_time"], rule["first_cycle"]) == ("1", "18", "3")


def test_example_suite_text_and_exit_status():
    args = ("--rules", str(ROOT / "examples" / "rules.json"))
    result = run(EXAMPLE, *args, "--fail-on-violation")
    assert result.returncode == 1
    assert "First failure at 25 ticks (cycle 3" in result.stdout
    assert "First failure at 35 ticks (cycle 4" in result.stdout
    assert run(EXAMPLE, *args).returncode == 0
    assert run(EXAMPLE, "--assert", "req |-> valid", "--fail-on-violation").returncode == 0


@pytest.mark.parametrize("text", [
    "valid &&", "(req", "ack ##4", "valid |-> ##[3:1] ready", "8'b222",
    "data[8]", "ack @ req", "$past(data,0)", "$past(req,65537)", "$wat(req)",
])
def test_bad_syntax_has_column_and_no_traceback(text):
    result = run(EXAMPLE, "--assert", text)
    assert result.returncode == 2 and "column" in result.stderr
    assert "Traceback" not in result.stderr


def test_no_clock_or_invalid_signal(tmp_path):
    path = tmp_path / "bad.vcd"
    path.write_text("$var wire 1 r req $end\n$enddefinitions $end\n#0 0r")
    assert "requires a clock" in run(path, "--assert", "req |=> req").stderr
    assert "unknown signal" in run(path, "--assert", "ghost").stderr
    assert run(path, "--assert", "!req").returncode == 0


def test_history_and_pending_work_are_bounded(tmp_path):
    path = trace(tmp_path, "1r\n" + "".join(f"#{t} {t%2}c\n" for t in range(1, 4001)))
    args = build_parser().parse_args(["-l", str(path), "--assert", "req |-> ##[1:3] $past(ack,2)"])
    suite = AssertionSuite(rule_specs(args))
    _, _, end = read_vcd(path, assertions=suite)
    rule = suite.rules[0]
    assert len(rule.expr.history) == 2 and len(rule.pending) == 3
    result, = suite.finish(end)
    assert result["failed"] == 2000 and result["incomplete"] == 3


@pytest.mark.parametrize("spec", [
    [], {"rules": "bad"}, [{"assert": "valid", "edge": "either"}],
    [{"assert": "valid", "bindings": {"valid": 2}}],
    [{"protocol": "other"}], [{"assert": "valid", "protocol": "req-ack"}],
    [{"assert": "valid", "reset_active": "low"}],
])
def test_malformed_rule_files_are_rejected(tmp_path, spec):
    file = tmp_path / "rules.json"
    file.write_text(json.dumps(spec))
    result = run(EXAMPLE, "--rules", str(file))
    assert result.returncode == 2 and "Traceback" not in result.stderr


def test_duplicate_leaf_names_and_attached_range(tmp_path):
    path = tmp_path / "names.vcd"
    path.write_text("""$scope module a $end
$var wire 2 a bus[0:1] $end
$upscope $end
$scope module b $end
$var wire 2 b bus $end
$upscope $end
$enddefinitions $end
#0 b10 a b11 b
""")
    assert "ambiguous signal" in run(path, "--assert", "bus[0]").stderr
    row, = results(path, "--assert", "a.bus[0] && !a.bus[1]")
    assert row["passed"] == 1


def test_no_false_pass_on_unknown_and_no_export_on_partial_input(tmp_path):
    path = trace(tmp_path, "#1 xr 1c #2 0c")
    ordinary, exact = results(path, "--assert", "req == req", "--assert", "req === req")
    assert ordinary["failed"] == 2 and exact["failed"] == 0
    path.write_text(path.read_text() + "#bad\n")
    result = run(path, "--assert", "req", "--fail-on-violation", "--tolerant", "-f", "json")
    assert result.returncode == 2 and not result.stdout
    assert "export suppressed" in result.stderr


def test_assertion_resolves_second_signal_alias(tmp_path):
    path = tmp_path / "aliased_assertion.vcd"
    path.write_text("""$timescale 1ns $end
$scope module tb $end
$var wire 1 c clk $end
$var wire 1 r req $end
$var wire 1 r request_alias $end
$upscope $end
$enddefinitions $end
#0 0c 0r
#1 1c 1r
#2 0c
""")

    row, = results(path, "--assert", "request_alias === request_alias")

    assert row["triggers"] == 3
    assert row["passed"] == 3
    assert row["failed"] == 0
