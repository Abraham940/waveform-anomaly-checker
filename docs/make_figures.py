#!/usr/bin/env python3
"""Render the README waveform figures straight from simulation.

For each case this script simulates the demo pipeline (clean or with an
injected bug), parses the VCD with wavecheck's own parser, runs the rules,
picks the first violation of the check that bug is supposed to trip, and
draws a timing diagram around it with the violation marked.

Every figure is written twice, light and dark, so the README can serve the
right one for the reader's GitHub theme.

    pip install matplotlib
    python docs/make_figures.py            # writes docs/img/*.png
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Polygon, Rectangle  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "examples" / "pipeline"))

from regress import simulate  # noqa: E402
from wavecheck import check_file, load_config, parse_vcd  # noqa: E402
from wavecheck.waveform import to_int  # noqa: E402

OUT = ROOT / "docs" / "img"
BUILD = ROOT / "examples" / "pipeline" / "build"

THEMES = {
    "light": dict(surface="#ffffff", ink="#191919", ink2="#666666", grid="#e7e7e7",
                  wire="#257de0", bus_fill="#eaf2fc", critical="#dc3c3d", good="#008a17"),
    "dark": dict(surface="#191919", ink="#efefef", ink2="#9c9c9c", grid="#303030",
                 wire="#338ced", bus_fill="#1d2a3a", critical="#eb6263", good="#0aac23"),
}


@dataclass
class Figure:
    name: str            # output file stem
    case: str            # simulation case (clean or BUG_*)
    title: str
    signals: list[str]
    check: str | None    # violation to mark; None = clean figure
    before: int = 8      # cycles shown before the marked cycle
    after: int = 6       # cycles shown after
    start_cycle: int | None = None   # for the clean figure


FIGURES = [
    Figure("clean_fetch", "clean",
           "Clean run: fetch requests under backpressure, 2 to 5 cycle memory latency",
           ["clk", "rst_n", "imem_valid", "imem_ready", "imem_addr", "imem_rvalid",
            "imem_rdata", "stall", "pc", "wb_valid", "wb_data"],
           None, start_cycle=2, after=30),
    Figure("bug_addr_change", "BUG_ADDR_CHANGE",
           "BUG_ADDR_CHANGE: address changes while the request is still waiting",
           ["clk", "imem_valid", "imem_ready", "imem_addr", "imem_rvalid", "pc"],
           "handshake.payload_changed", before=6, after=6),
    Figure("bug_drop_valid", "BUG_DROP_VALID",
           "BUG_DROP_VALID: request withdrawn before ready accepted it",
           ["clk", "imem_valid", "imem_ready", "imem_addr", "stall"],
           "handshake.valid_dropped", before=6, after=5),
    Figure("bug_slow_mem", "BUG_SLOW_MEM",
           "BUG_SLOW_MEM: response arrives after the 6-cycle limit",
           ["clk", "imem_valid", "imem_ready", "imem_rvalid", "imem_rdata", "stall"],
           "latency.timeout", before=10, after=10),
    Figure("bug_deadlock", "BUG_DEADLOCK",
           "BUG_DEADLOCK: memory stops accepting requests and the core hangs",
           ["clk", "imem_valid", "imem_ready", "stall", "pc", "retired"],
           "progress.no_progress", before=40, after=8),
    Figure("bug_x_data", "BUG_X_DATA",
           "BUG_X_DATA: one uninitialized word turns the PC into X",
           ["clk", "imem_rvalid", "imem_rdata", "pc", "imem_addr", "wb_valid", "wb_data"],
           "no_x.unknown", before=5, after=10),
    Figure("bug_double_wb", "BUG_DOUBLE_WB",
           "BUG_DOUBLE_WB: writeback strobe held for two cycles",
           ["clk", "imem_rvalid", "wb_valid", "wb_data", "retired"],
           "pulse.too_long", before=6, after=5),
    Figure("bug_glitch", "BUG_GLITCH",
           "BUG_GLITCH: a 1 ns runt pulse on ready between clock edges",
           ["clk", "imem_valid", "imem_ready", "imem_rvalid"],
           "glitch.glitch", before=2, after=3),
]


def fmt_value(v: str) -> str:
    n = to_int(v)
    if n is None:
        if set(v) == {"x"}:
            return "X"
        if set(v) == {"z"}:
            return "Z"
        return "partly X"
    return f"{n:x}"


def segments(sig, t0, t1):
    """(start, end, value) pieces of a signal inside [t0, t1)."""
    out = []
    cur_t, cur_v = t0, sig.value_at(t0)
    for t, v in zip(sig.times, sig.values):
        if t <= t0:
            continue
        if t >= t1:
            break
        out.append((cur_t, t, cur_v))
        cur_t, cur_v = t, v
    out.append((cur_t, t1, cur_v))
    return out


def draw_bit(ax, segs, y, h, c):
    xs, ys = [], []
    for a, b, v in segs:
        if v in ("x", "z"):
            ax.add_patch(Rectangle((a, y + 0.15 * h), b - a, 0.7 * h, facecolor="none",
                                   edgecolor=c["critical"], hatch="////", linewidth=0))
            ax.plot([a, b], [y + 0.5 * h] * 2, color=c["critical"], linewidth=1.5)
            if xs:
                ax.plot(xs, ys, color=c["wire"], linewidth=2, solid_joinstyle="miter")
            xs, ys = [], []
            continue
        level = y + (0.85 if v == "1" else 0.15) * h
        xs += [a, b]
        ys += [level, level]
    if xs:
        ax.plot(xs, ys, color=c["wire"], linewidth=2, solid_joinstyle="miter")


def draw_clock(ax, segs, y, h, c):
    xs, ys = [], []
    for a, b, v in segs:
        level = y + (0.85 if v == "1" else 0.15) * h
        xs += [a, b]
        ys += [level, level]
    ax.plot(xs, ys, color=c["ink2"], linewidth=1.2, solid_joinstyle="miter")


def draw_bus(ax, segs, y, h, c, slant, px_per_unit):
    lo, hi, mid = y + 0.15 * h, y + 0.85 * h, y + 0.5 * h
    for a, b, v in segs:
        s = min(slant, (b - a) / 2)
        pts = [(a, mid), (a + s, hi), (b - s, hi), (b, mid), (b - s, lo), (a + s, lo)]
        unknown = to_int(v) is None
        ax.add_patch(Polygon(pts, closed=True,
                             facecolor="none" if unknown else c["bus_fill"],
                             edgecolor=c["critical"] if unknown else c["wire"],
                             hatch="////" if unknown else None, linewidth=1.5))
        label = fmt_value(v)
        if (b - a) * px_per_unit > 9 * len(label) + 10:
            box = dict(boxstyle="round,pad=0.35", facecolor=c["surface"], edgecolor="none") \
                if unknown else None
            ax.text((a + b) / 2, mid, label, ha="center",
                    va="center", fontsize=9, family="DejaVu Sans Mono", bbox=box,
                    color=c["critical"] if unknown else c["ink"])


def span_start(v):
    """Cycle where a multi-cycle violation began, read from its message."""
    if v.check == "latency.timeout":
        return int(v.message.split("at cycle ")[-1])
    if v.check == "progress.no_progress":
        return int(v.message.split("since cycle ")[1].split()[0])
    return None


def span_label(v, n):
    if v.check == "latency.timeout":
        return f"{n} cycles without a response, limit 6"
    return f"{n} cycles with no change, limit {n}"


def render(fig_spec: Figure, wave, edges, violation, theme: str) -> Path:
    c = THEMES[theme]
    if violation is not None:
        k = violation.cycle
        k0, k1 = max(0, k - fig_spec.before), min(len(edges) - 1, k + fig_spec.after)
        span = span_start(violation)
        if span is not None:
            k0 = max(0, span - 4)
    else:
        k0 = fig_spec.start_cycle or 0
        k1 = min(len(edges) - 1, k0 + fig_spec.after)

    period = edges[1] - edges[0]
    t0, t1 = edges[k0] - period * 0.75, edges[k1] + period * 0.5

    rows = fig_spec.signals
    row_h, gap = 1.0, 0.45
    width_in = 13
    height_in = 1.5 + 0.48 * len(rows)
    fig, ax = plt.subplots(figsize=(width_in, height_in), dpi=150)
    fig.patch.set_facecolor(c["surface"])
    ax.set_facecolor(c["surface"])

    plot_left = 0.13
    ax.set_position([plot_left, 0.06, 0.85, 1 - 0.06 - (1.05 / height_in)])
    px_per_unit = (width_in * 0.85 * 150) / (t1 - t0)

    total_h = len(rows) * (row_h + gap)
    ax.set_xlim(t0, t1)
    ax.set_ylim(-0.45, total_h + 0.5)
    ax.axis("off")

    # cycle gridlines at each rising edge, with sparse cycle numbers
    step = 1 if k1 - k0 <= 20 else 5
    flagged = getattr(violation, "cycle", -1)
    for k in range(k0, k1 + 1):
        ax.plot([edges[k]] * 2, [-0.3, total_h], color=c["grid"], linewidth=0.8, zorder=0)
        near_flag = abs(k - flagged) < max(2, step) and k != flagged
        if ((k - k0) % step == 0 and not near_flag) or k == flagged:
            ax.text(edges[k], total_h + 0.05, str(k), ha="center", va="bottom",
                    fontsize=8 if k == flagged else 7.5,
                    color=c["critical"] if k == flagged else c["ink2"],
                    weight="bold" if k == flagged else "normal")

    # violation marker
    if violation is not None:
        ke = violation.cycle
        span = span_start(violation)
        if span is not None:
            ax.axvspan(edges[span], edges[ke], ymax=total_h / (total_h + 0.5),
                       color=c["critical"], alpha=0.08, zorder=0)
            ax.annotate("", xy=(edges[ke], -0.15), xytext=(edges[span], -0.15),
                        arrowprops=dict(arrowstyle="<->", color=c["critical"], lw=1.2))
            ax.text((edges[span] + edges[ke]) / 2, -0.25, span_label(violation, ke - span),
                    ha="center", va="top", fontsize=8.5, color=c["critical"],
                    bbox=dict(boxstyle="round,pad=0.2", facecolor=c["surface"], edgecolor="none"))
        elif violation.check.startswith("glitch."):
            ax.axvspan(edges[ke], edges[ke] + period, ymax=total_h / (total_h + 0.5),
                       color=c["critical"], alpha=0.12, zorder=0)
        else:
            ax.axvspan(edges[ke] - period, edges[ke], ymax=total_h / (total_h + 0.5),
                       color=c["critical"], alpha=0.12, zorder=0)
        ax.plot([edges[ke]] * 2, [-0.3, total_h], color=c["critical"], linewidth=1.4,
                linestyle=(0, (4, 3)))

    for i, name in enumerate(rows):
        sig = wave.find(name)
        y = total_h - (i + 1) * (row_h + gap) + gap / 2
        label = name if sig.width == 1 else f"{name}[{sig.width - 1}:0]"
        ax.text(t0 - (t1 - t0) * 0.012, y + 0.5 * row_h, label, ha="right", va="center",
                fontsize=9.5, color=c["ink"], family="DejaVu Sans Mono")
        segs = segments(sig, t0, t1)
        if name == "clk":
            draw_clock(ax, segs, y, row_h, c)
        elif sig.width == 1:
            draw_bit(ax, segs, y, row_h, c)
        else:
            draw_bus(ax, segs, y, row_h, c, slant=period * 0.12, px_per_unit=px_per_unit)

    # title + the checker's own message as the subtitle
    fig.text(0.015, 1 - 0.32 / height_in, fig_spec.title, fontsize=12.5,
             color=c["ink"], weight="bold", va="center")
    if violation is not None:
        sub = (f"wavecheck: {violation.check} @ cycle {violation.cycle}  |  "
               f"{violation.message}")
        color = c["critical"]
    else:
        sub = "wavecheck: 0 violations across 11 rules"
        color = c["good"]
    if len(sub) > 150:
        sub = sub[:147] + "..."
    fig.text(0.015, 1 - 0.7 / height_in, sub, fontsize=9.5, color=color, va="center")

    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"{fig_spec.name}_{theme}.png"
    fig.savefig(path, facecolor=c["surface"])
    plt.close(fig)
    return path


def main() -> int:
    cfg = load_config(ROOT / "examples" / "pipeline" / "rules.toml")
    BUILD.mkdir(parents=True, exist_ok=True)
    for spec in FIGURES:
        vcd = simulate(spec.case, BUILD, 3000)
        result = check_file(cfg, vcd)
        violation = None
        if spec.check:
            matches = [v for v in result.violations if v.check == spec.check]
            if not matches:
                print(f"{spec.name}: expected {spec.check} but it did not fire", file=sys.stderr)
                return 1
            violation = matches[0]
        wave = parse_vcd(vcd, keep=list(dict.fromkeys(
            [f"tb.{s}" for s in spec.signals])))
        clk = wave.find("tb.clk")
        edges = wave.edges(clk)
        for theme in THEMES:
            print("wrote", render(spec, wave, edges, violation, theme).relative_to(ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
