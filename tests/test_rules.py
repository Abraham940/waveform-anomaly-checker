import pytest

from wavecheck.rules import ConfigError

from helpers import checks, clocked, run

R = 2  # reset cycles added by the helper; violation cycles are offset by this

HS = {"type": "handshake", "name": "hs", "valid": "valid", "ready": "ready",
      "payload": ["data"]}
SIGS = {"valid": 1, "ready": 1, "data": 8}


# ----------------------------------------------------------------- handshake

def test_handshake_clean_transfer_with_backpressure():
    rows = [
        {"valid": 1, "data": 5},
        {},                       # waiting, data held
        {"ready": 1},             # transfer
        {"valid": 0, "ready": 0},
    ]
    assert run(clocked(SIGS, rows), [HS]).violations == []


def test_handshake_valid_dropped():
    rows = [{"valid": 1, "data": 5}, {"valid": 0}]
    assert checks(run(clocked(SIGS, rows), [HS])) == [("handshake.valid_dropped", R + 1)]


def test_handshake_payload_changed_while_waiting():
    rows = [{"valid": 1, "data": 5}, {"data": 6}, {"ready": 1}]
    res = run(clocked(SIGS, rows), [HS])
    assert checks(res) == [("handshake.payload_changed", R + 1)]
    assert "0x5 -> 0x6" in res.violations[0].message


def test_handshake_payload_may_change_after_transfer():
    rows = [{"valid": 1, "ready": 1, "data": 5}, {"data": 6}, {"data": 7}]
    assert run(clocked(SIGS, rows), [HS]).violations == []


def test_handshake_stall_reported_once_per_wait():
    rows = [{"valid": 1}] + [{}] * 5 + [{"ready": 1}]
    res = run(clocked(SIGS, rows), [dict(HS, max_wait=3)])
    assert checks(res) == [("handshake.stall", R + 3)]
    assert res.violations[0].category == "stall"


def test_handshake_unknowns():
    # ready = x counts as "not ready", so the X payload must also stay put.
    rows = [{"valid": "x"}, {"valid": 1, "ready": "x", "data": "0000xxxx"}, {"ready": 1}]
    found = [c for c, _ in checks(run(clocked(SIGS, rows), [HS]))]
    assert found == ["handshake.valid_unknown", "handshake.ready_unknown",
                     "handshake.payload_unknown"]


def test_handshake_ignores_reset():
    # Garbage during reset must not count.
    lines = clocked(SIGS, [{"valid": 0}], reset=3)
    assert run(lines, [HS]).violations == []


# ------------------------------------------------------------------- latency

LAT = {"type": "latency", "name": "lat", "start": "req", "end": "ack", "max_cycles": 3}


def test_latency_ok_and_timeout():
    sigs = {"req": 1, "ack": 1}
    ok = [{"req": 1}, {"req": 0}, {"ack": 1}, {"ack": 0}]
    assert run(clocked(sigs, ok), [LAT]).violations == []

    late = [{"req": 1}, {"req": 0}, {}, {}, {}, {"ack": 1}, {"ack": 0}]
    # 4 cycles after start is the first one over the limit; the late ack is
    # absorbed by the timed-out request instead of being reported twice.
    assert checks(run(clocked(sigs, late), [LAT])) == [("latency.timeout", R + 4)]


def test_latency_too_fast_and_orphan_end():
    sigs = {"req": 1, "ack": 1}
    rows = [{"ack": 1}, {"ack": 0, "req": 1}, {"req": 0, "ack": 1}, {"ack": 0}]
    res = run(clocked(sigs, rows), [dict(LAT, min_cycles=2)])
    assert checks(res) == [("latency.end_without_start", R), ("latency.too_fast", R + 2)]


def test_latency_and_of_signals_and_outstanding_limit():
    sigs = {"v": 1, "r": 1, "ack": 1}
    rows = [{"v": 1}, {"r": 1}, {"v": 1}, {"r": 0}, {"ack": 1}, {"ack": 0}]
    rule = dict(LAT, start=["v", "r"], max_outstanding=1, max_cycles=5)
    # accept at row 1 and row 2 -> two outstanding
    assert checks(run(clocked(sigs, rows), [rule])) == [("latency.too_many_outstanding", R + 2)]


def test_latency_same_cycle():
    sigs = {"req": 1, "ack": 1}
    rows = [{"req": 1, "ack": 1}, {"req": 0, "ack": 0}]
    rule = dict(LAT, min_cycles=0, same_cycle=True)
    assert run(clocked(sigs, rows), [rule]).violations == []
    with pytest.raises(ConfigError, match="same_cycle"):
        run(clocked(sigs, rows), [dict(LAT, min_cycles=0)])


# --------------------------------------------------------------------- pulse

def test_pulse_too_long_and_too_short():
    sigs = {"s": 1}
    rows = [{"s": 1}, {"s": 1}, {"s": 0}, {"s": 1}, {"s": 0}]
    rule = {"type": "pulse", "signal": "s", "min_cycles": 2, "max_cycles": 2}
    assert checks(run(clocked(sigs, rows), [rule])) == [("pulse.too_short", R + 3)]
    rule = {"type": "pulse", "signal": "s", "max_cycles": 1}
    assert checks(run(clocked(sigs, rows), [rule])) == [("pulse.too_long", R + 1)]


def test_pulse_active_low():
    sigs = {"s_n": 1}
    rows = [{"s_n": 1}, {"s_n": 0}, {"s_n": 0}, {"s_n": 1}]
    rule = {"type": "pulse", "signal": "s_n", "level": 0, "max_cycles": 1}
    assert checks(run(clocked(sigs, rows), [rule])) == [("pulse.too_long", R + 2)]


# -------------------------------------------------------------------- glitch

GLITCH_VCD = """\
$timescale 1ns $end
$scope module tb $end
$var wire 1 ! clk $end
$var wire 1 " rst_n $end
$var wire 1 # s $end
$upscope $end
$enddefinitions $end
#0
0!
1"
0#
#5
1!
1#
#10
0!
#12
0#
#13
1#
#15
1!
#18
0#
#20
0!
#25
1!
""".splitlines()


def test_glitch_and_unaligned():
    rule = {"type": "glitch", "signals": ["s"]}
    assert checks(run(GLITCH_VCD, [rule])) == [("glitch.glitch", 0)]
    aligned = {"type": "glitch", "signals": ["s"], "aligned": True}
    assert checks(run(GLITCH_VCD, [aligned])) == [("glitch.glitch", 0), ("glitch.unaligned", 1)]


# --------------------------------------------------------- stall / progress

def test_stall_episode():
    sigs = {"st": 1}
    rows = [{"st": 1}] * 5 + [{"st": 0}] + [{"st": 1}] * 2
    rule = {"type": "stall", "signal": "st", "max_cycles": 3}
    res = run(clocked(sigs, rows), [rule])
    assert checks(res) == [("stall.stall", R + 3)]
    assert "held for 5 cycles" in res.violations[0].message


def test_progress_hang_and_enable():
    sigs = {"pc": 8, "en": 1}
    rows = [{"pc": 1, "en": 1}, {"pc": 2}, {}, {}, {}, {"pc": 3}]
    rule = {"type": "progress", "signal": "pc", "max_cycles": 3}
    assert checks(run(clocked(sigs, rows), [rule])) == [("progress.no_progress", R + 4)]

    # With enable low during the quiet stretch, nothing is reported.
    rows = [{"pc": 1, "en": 1}, {"pc": 2, "en": 0}, {}, {}, {}, {"pc": 3, "en": 1}]
    rule = dict(rule, enable="en")
    assert run(clocked(sigs, rows), [rule]).violations == []


# --------------------------------------------------------------------- no_x

def test_no_x_with_and_without_qualifier():
    sigs = {"v": 1, "d": 4}
    rows = [{"d": "xxxx"}, {"d": "xxxx"}, {"v": 1, "d": "0001"}, {"v": 1, "d": "x001"}, {"v": 0}]
    always = {"type": "no_x", "name": "a", "signals": ["d"]}
    gated = {"type": "no_x", "name": "g", "signals": ["d"], "when": "v"}
    res = run(clocked(sigs, rows), [always, gated])
    assert checks(res) == [("no_x.unknown", R), ("no_x.unknown", R + 3), ("no_x.unknown", R + 3)]
    assert [v.rule for v in res.violations] == ["a", "a", "g"]


# ------------------------------------------------------------------- config

@pytest.mark.parametrize("rule, msg", [
    ({"type": "nope"}, "unknown type"),
    ({"type": "stall", "signal": "s"}, "missing 'max_cycles'"),
    ({"type": "stall", "signal": "s", "max_cycles": 0}, "> 0"),
    ({"type": "stall", "signal": "s", "max_cycles": "3"}, "must be int"),
    ({"type": "stall", "signal": "s", "max_cycles": 3, "typo": 1}, "unknown parameter"),
    ({"type": "latency", "start": "a", "end": "b", "max_cycles": 2, "min_cycles": 3}, "min_cycles >"),
])
def test_bad_rule_config(rule, msg):
    with pytest.raises(ConfigError, match=msg):
        run(clocked({"s": 1}, [{}]), [rule])


def test_missing_signal_is_config_error():
    with pytest.raises(ConfigError, match="not in waveform"):
        run(clocked({"s": 1}, [{}]), [{"type": "stall", "signal": "nope", "max_cycles": 2}])


def test_holdoff_skips_cycles_after_reset():
    sigs = {"valid": 1, "ready": 1, "data": 8}
    rows = [{"valid": 1}, {"valid": 0}, {}]
    assert checks(run(clocked(sigs, rows), [HS])) == [("handshake.valid_dropped", R + 1)]
    assert run(clocked(sigs, rows), [HS], holdoff=2).violations == []
