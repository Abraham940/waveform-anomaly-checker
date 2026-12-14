#!/usr/bin/env python3
"""Bug-injection regression for the mini_pipe demo.

Builds the design once clean and once per injected bug, simulates each with
Icarus Verilog, runs wavecheck, and checks two things:

  1. the clean build produces zero violations (no false positives)
  2. every buggy build produces the check it is supposed to trip
     (no false negatives)

That second part is the point: it proves the checker actually catches each
class of bug, instead of just passing because it never looks at anything.

    python examples/pipeline/regress.py [--cycles N] [--keep]
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

from wavecheck import check_file, load_config  # noqa: E402

SOURCES = ["rtl/mini_pipe.v", "tb/imem_model.v", "tb/tb.v"]

# case name -> checks that MUST appear (empty = must be completely clean)
CASES: dict[str, list[str]] = {
    "clean":           [],
    "BUG_DROP_VALID":  ["handshake.valid_dropped"],
    "BUG_ADDR_CHANGE": ["handshake.payload_changed"],
    "BUG_SLOW_MEM":    ["latency.timeout"],
    "BUG_DEADLOCK":    ["handshake.stall", "stall.stall", "progress.no_progress"],
    "BUG_DOUBLE_WB":   ["pulse.too_long"],
    "BUG_X_DATA":      ["no_x.unknown"],
    "BUG_GLITCH":      ["glitch.glitch"],
}


def simulate(case: str, build: Path, cycles: int) -> Path:
    vvp = build / f"{case}.vvp"
    vcd = build / f"{case}.vcd"
    cmd = ["iverilog", "-g2012", "-o", str(vvp)]
    if case != "clean":
        cmd.append(f"-D{case}")
    cmd += [str(HERE / s) for s in SOURCES]
    subprocess.run(cmd, check=True)
    subprocess.run(["vvp", "-n", str(vvp), f"+vcd={vcd}", f"+cycles={cycles}"],
                   check=True, stdout=subprocess.DEVNULL)
    return vcd


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cycles", type=int, default=3000)
    ap.add_argument("--build", default=str(HERE / "build"))
    ap.add_argument("--only", nargs="*", help="run just these cases")
    args = ap.parse_args()

    if not shutil.which("iverilog"):
        print("iverilog not found; install Icarus Verilog", file=sys.stderr)
        return 2

    build = Path(args.build)
    build.mkdir(parents=True, exist_ok=True)
    cfg = load_config(HERE / "rules.toml")

    failures = 0
    print(f"{'case':<17} {'violations':>10}  checks hit")
    for case, expected in CASES.items():
        if args.only and case not in args.only:
            continue
        vcd = simulate(case, build, args.cycles)
        result = check_file(cfg, vcd)
        hit = sorted({v.check for v in result.violations})
        if expected:
            missing = [c for c in expected if c not in hit]
            ok = not missing
            note = f"missing {missing}" if missing else ""
        else:
            ok = not result.violations
            note = "" if ok else "false positive(s) on the clean design"
        failures += not ok
        status = "PASS" if ok else "FAIL"
        print(f"{case:<17} {len(result.violations):>10}  {', '.join(hit) or '-'}  "
              f"[{status}] {note}")

    print()
    print("all cases behaved as expected" if not failures else f"{failures} case(s) FAILED")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
