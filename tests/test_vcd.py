import pytest

from wavecheck.vcd import VCDParseError, parse_vcd
from wavecheck.waveform import SignalNotFound, to_int, truthy

HEADER = """\
$date today $end
$version handwritten $end
$timescale 10 ps $end
$scope module top $end
$var wire 1 ! clk $end
$var reg 8 " data [7:0] $end
$scope module u0 $end
$var wire 1 ! clk_in $end
$var wire 4 # nib[3:0] $end
$var wire 1 $ bus[2] $end
$upscope $end
$upscope $end
$enddefinitions $end
"""


def parse(body: str, **kw):
    return parse_vcd((HEADER + body).splitlines(), **kw)


def test_header_names_widths_and_timescale():
    w = parse("#0\n0!\n")
    assert set(w.signals) == {"top.clk", "top.data", "top.u0.clk_in", "top.u0.nib", "top.u0.bus[2]"}
    assert w.signals["top.data"].width == 8
    assert w.timescale_fs == 10 * 1000
    assert w.date == "today"
    assert w.time_ns(100) == 1.0


def test_vector_extension_rules():
    w = parse("#0\nb101 \"\nbx1 #\n#5\nbz \"\n")
    data = w.signals["top.data"]
    assert data.values == ["00000101", "zzzzzzzz"]   # 0-pad, then z-pad
    assert w.signals["top.u0.nib"].values == ["xxx1"]  # x-pad


def test_aliases_share_changes():
    w = parse("#0\n0!\n#5\n1!\n")
    assert w.signals["top.clk"].times == w.signals["top.u0.clk_in"].times == [0, 5]


def test_dumpvars_and_repeated_values_are_collapsed():
    w = parse("#0\n$dumpvars\n0!\nb0 \"\n$end\n#5\n0!\n#10\n1!\n#10\n1!\n")
    assert w.signals["top.clk"].times == [0, 10]


def test_same_timestep_last_value_wins():
    w = parse("#0\n0!\n#5\n1!\n0!\n")
    clk = w.signals["top.clk"]
    assert clk.times == [0] and clk.values == ["0"]


def test_value_before_vs_value_at():
    w = parse("#0\nb1 \"\n#10\nb10 \"\n")
    d = w.signals["top.data"]
    assert to_int(d.value_before(10)) == 1   # what a flop at t=10 samples
    assert to_int(d.value_at(10)) == 2
    assert d.value_before(0) == "x" * 8       # nothing before time zero


def test_edges_follow_verilog_semantics():
    w = parse("#0\n0!\n#5\n1!\n#10\n0!\n#15\nx!\n#20\n1!\n")
    assert w.edges(w.signals["top.clk"]) == [5, 20]
    assert w.edges(w.signals["top.clk"], "negedge") == [10]


def test_keep_filters_signals_and_suffix_lookup():
    w = parse("#0\n0!\nb1 \"\n", keep=["data"])
    assert list(w.signals) == ["top.data"]
    with pytest.raises(SignalNotFound):
        w.find("clk")


def test_find_suffix_and_alias_resolution():
    w = parse("#0\n0!\n")
    assert w.find("u0.nib").name == "top.u0.nib"
    assert w.find("nib").name == "top.u0.nib"


def test_find_reports_ambiguity_and_hints():
    lines = HEADER.replace('$var wire 1 $ bus[2] $end', '$var wire 1 $ bus[2] $end\n$var wire 8 % data $end')
    w = parse_vcd((lines + "#0\n").splitlines())
    with pytest.raises(SignalNotFound, match="ambiguous"):
        w.find("data")
    with pytest.raises(SignalNotFound, match="did you mean"):
        w.find("other.data")


@pytest.mark.parametrize("body, msg", [
    ("#5\n#3\n", "backwards"),
    ("#0\nb102 \"\n", "bad vector"),
    ("#0\nq!\n", "unexpected token"),
    ("#0\nb1\n", "no identifier"),
])
def test_body_errors(body, msg):
    with pytest.raises(VCDParseError, match=msg):
        parse(body)


def test_header_errors():
    with pytest.raises(VCDParseError, match="enddefinitions"):
        parse_vcd(["$scope module a $end"])
    with pytest.raises(VCDParseError, match="timescale"):
        parse_vcd(["$timescale 3 ns $end", "$enddefinitions $end"])


def test_truthy():
    assert truthy("0") is False and truthy("1") is True
    assert truthy("x") is None
    assert truthy("x1") is True      # a known 1 makes the vector true
    assert truthy("x0") is None
