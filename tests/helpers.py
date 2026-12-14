"""Build small clocked VCDs in tests without needing a simulator.

`clocked(signals, rows)` produces a dump where:
  * tb.clk rises at t = 10k + 5 for every cycle k
  * row k's values are applied at t = 10k, so edge k samples row k
  * the first `reset` cycles hold tb.rst_n low (all signals 0)

Violation cycles are therefore `reset + row_index`.
"""

from __future__ import annotations

from wavecheck import config_from_dict, parse_vcd, run_checks

_IDS = "!\"#$%&'()*+,-./:;<=>?@ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def _val(value, width: int) -> str:
    if isinstance(value, str):
        bits = value.lower()
    else:
        bits = format(value, f"0{width}b")
    return bits if width == 1 else f"b{bits} "


def clocked(signals: dict[str, int], rows: list[dict], reset: int = 2) -> list[str]:
    names = ["clk", "rst_n", *signals]
    widths = {"clk": 1, "rst_n": 1, **signals}
    ids = {n: _IDS[i] for i, n in enumerate(names)}
    out = ["$timescale 1ns $end", "$scope module tb $end"]
    for n in names:
        out.append(f"$var wire {widths[n]} {ids[n]} {n} $end")
    out += ["$upscope $end", "$enddefinitions $end"]

    all_rows = [{"rst_n": 0}] * reset + [dict(r, rst_n=1) for r in rows]
    current = {n: 0 for n in names}

    def emit(name, value):
        out.append(_val(value, widths[name]) + ids[name])

    out.append("#0")
    for n in names:
        emit(n, 0)
    for k, row in enumerate(all_rows):
        t = 10 * k
        if k:
            out.append(f"#{t}")
            emit("clk", 0)
        for n in signals:
            value = row.get(n, current[n])
            if value != current[n]:
                emit(n, value)
                current[n] = value
        if row["rst_n"] != current["rst_n"]:
            emit("rst_n", row["rst_n"])
            current["rst_n"] = row["rst_n"]
        out.append(f"#{t + 5}")
        emit("clk", 1)
    out.append(f"#{10 * len(all_rows)}")
    emit("clk", 0)
    return out


def run(lines: list[str], rules: list[dict], holdoff: int = 0):
    cfg = config_from_dict({
        "clock": {"signal": "clk"},
        "reset": {"signal": "rst_n", "active": 0, "holdoff": holdoff},
        "rules": rules,
    })
    return run_checks(cfg, parse_vcd(lines))


def checks(result) -> list[tuple[str, int]]:
    return [(v.check, v.cycle) for v in result.violations]
