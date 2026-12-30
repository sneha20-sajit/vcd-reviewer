
from vcdreviewer.parser import read_vcd


def test_real_valued_signal_changes_are_processed_without_history(tmp_path):
    vcd_content = """$timescale 1ns $end
$scope module tb $end
$var real 1 ! temperature $end
$upscope $end
$enddefinitions $end
#0
r25.0 !
#10
R26.5 !
"""

    vcd_file = tmp_path / "real_signal.vcd"
    vcd_file.write_text(vcd_content)

    signals, timescale, end_time = read_vcd(vcd_file)

    assert signals["!"]["name"] == "tb.temperature"

    stats = signals["!"]["stats"]

    assert stats["has_changes"] is True
    assert stats["toggle_count"] == 2
    assert stats["previous_value"] == "26.5"
    assert stats["previous_time"] == 10
    assert "changes" not in signals["!"]

    assert end_time == 10


def test_aliased_signals_preserve_names_and_ranges(tmp_path):
    vcd_content = """$timescale 1ns $end
$scope module tb $end
$var wire 8 ! data_bus [7:0] $end
$var wire 8 ! data_alias [7:0] $end
$var wire 1 " clk $end
$upscope $end
$enddefinitions $end
#0
b00000000 !
0"
#5
b11111111 !
1"
"""

    path = tmp_path / "aliased_signals.vcd"
    path.write_text(vcd_content)

    signals, _, _ = read_vcd(path)

    assert len(signals) == 2
    assert signals["!"]["name"] == "tb.data_bus"
    assert signals["!"]["aliases"] == [
        "tb.data_bus[7:0]",
        "tb.data_alias[7:0]",
    ]
