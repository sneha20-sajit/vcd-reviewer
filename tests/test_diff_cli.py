import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = str(ROOT / "vcd-reviewer.py")


def run(*args):
    return subprocess.run(
        [sys.executable, SCRIPT, *args],
        capture_output=True,
        text=True,
    )


def write_vcd(path, data_values, timescale="1ns"):
    content = f"""$timescale {timescale} $end
$scope module tb $end
$var wire 1 ! clk $end
$var reg 4 # data $end
$upscope $end
$enddefinitions $end
#0
$dumpvars
0!
b{data_values[0]} #
$end
#5
1!
#10
0!
#15
b{data_values[1]} #
"""
    path.write_text(content, encoding="utf-8")
    return str(path)


def test_cli_identical_waveforms_report_no_differences(tmp_path):
    baseline = write_vcd(
        tmp_path / "baseline.vcd", ["0000", "0001"]
    )
    target = write_vcd(
        tmp_path / "target.vcd", ["0000", "0001"]
    )

    result = run("--compare", baseline, "--load", target)

    assert result.returncode == 0, result.stderr
    assert "RESULT: IDENTICAL" in result.stdout
    assert "Mismatch count: 0" in result.stdout


def test_cli_detects_waveform_differences(tmp_path):
    baseline = write_vcd(
        tmp_path / "baseline.vcd", ["0000", "0001"]
    )
    target = write_vcd(
        tmp_path / "target.vcd", ["0000", "0011"]
    )

    result = run("--compare", baseline, "--load", target)

    assert result.returncode == 0, result.stderr
    assert "Mismatch count:" in result.stdout
    assert "First divergence:" in result.stdout
    assert "RESULT: DIFFERENCES FOUND" in result.stdout


def test_cli_fail_on_diff_exit_code(tmp_path):
    baseline = write_vcd(
        tmp_path / "baseline.vcd", ["0000", "0001"]
    )
    identical = write_vcd(
        tmp_path / "identical.vcd", ["0000", "0001"]
    )
    different = write_vcd(
        tmp_path / "different.vcd", ["0000", "0011"]
    )

    same_result = run(
        "--compare", baseline,
        "--load", identical,
        "--fail-on-diff",
    )
    diff_result = run(
        "--compare", baseline,
        "--load", different,
        "--fail-on-diff",
    )

    assert same_result.returncode == 0, same_result.stderr
    assert diff_result.returncode == 1, diff_result.stderr


def test_cli_json_and_csv_formats(tmp_path):
    baseline = write_vcd(
        tmp_path / "baseline.vcd", ["0000", "0001"]
    )
    target = write_vcd(
        tmp_path / "target.vcd", ["0000", "0011"]
    )

    json_result = run(
        "--compare", baseline,
        "--load", target,
        "--format", "json",
    )
    csv_result = run(
        "--compare", baseline,
        "--load", target,
        "--format", "csv",
    )

    assert json_result.returncode == 0, json_result.stderr
    assert '"mismatch_count"' in json_result.stdout

    assert csv_result.returncode == 0, csv_result.stderr
    assert "mismatch_count" in csv_result.stdout


def test_cli_missing_baseline_gives_friendly_error(tmp_path):
    target = write_vcd(
        tmp_path / "target.vcd", ["0000", "0001"]
    )
    missing = tmp_path / "missing.vcd"

    result = run(
        "--compare", str(missing),
        "--load", target,
    )

    assert result.returncode != 0
    assert "cannot read file" in result.stderr


def test_cli_fail_on_diff_requires_compare(tmp_path):
    target = write_vcd(
        tmp_path / "target.vcd", ["0000", "0001"]
    )

    result = run(
        "--load", target,
        "--fail-on-diff",
    )

    assert result.returncode != 0
    assert "--fail-on-diff requires --compare" in result.stderr


def write_aliased_bus_vcd(path, data_values):
    content = f"""$timescale 1ns $end
$scope module tb $end
$var wire 1 ! clk $end
$var reg 4 # data_bus [7:0] $end
$var reg 4 # data_alias [7:0] $end
$upscope $end
$enddefinitions $end
#0
$dumpvars
0!
b{data_values[0]} #
$end
#5
1!
#10
0!
#15
b{data_values[1]} #
"""
    path.write_text(content, encoding="utf-8")
    return str(path)


def test_cli_detects_differences_in_aliased_buses(tmp_path):
    baseline = write_aliased_bus_vcd(
        tmp_path / "baseline_alias.vcd", ["0000", "0001"]
    )
    target = write_aliased_bus_vcd(
        tmp_path / "target_alias.vcd", ["0000", "0011"]
    )

    result = run("--compare", baseline, "--load", target)

    assert result.returncode == 0, result.stderr
    assert "Mismatch count:" in result.stdout
    assert "RESULT: DIFFERENCES FOUND" in result.stdout
