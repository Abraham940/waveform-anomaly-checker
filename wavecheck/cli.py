"""Command line interface.

    wavecheck check    sim.vcd -c rules.toml [--baseline b.json] [--json r.json]
                                             [--junit r.xml] [--github]
    wavecheck baseline sim.vcd -c rules.toml -o b.json [--mode exact|count]
    wavecheck signals  sim.vcd [--grep text]
    wavecheck rules

Exit codes: 0 = no new violations, 1 = new violations, 2 = usage/config/parse error.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from . import __version__
from .baseline import compare, load_baseline, write_baseline
from .config import load_config
from .engine import check_file
from .report import (github_annotations, json_report, junit_report, markdown_summary,
                     text_report)
from .rules import REGISTRY, ConfigError
from .vcd import VCDParseError, parse_vcd

EXIT_PASS, EXIT_FAIL, EXIT_ERROR = 0, 1, 2


def _cmd_check(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    result = check_file(cfg, args.vcd)
    baseline = load_baseline(args.baseline) if args.baseline else None
    cmp = compare(result, baseline)

    if not args.quiet:
        color = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
        sys.stdout.write(text_report(result, cmp, max_shown=args.max_shown, color=color))
    if args.json:
        Path(args.json).write_text(json_report(result, cmp), encoding="utf-8")
    if args.junit:
        Path(args.junit).write_text(junit_report(result, cmp), encoding="utf-8")
    if args.github:
        sys.stdout.write(github_annotations(result, cmp))
        summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary:
            with open(summary, "a", encoding="utf-8") as fh:
                fh.write(markdown_summary(result, cmp))
    return EXIT_PASS if cmp.passed else EXIT_FAIL


def _cmd_baseline(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    result = check_file(cfg, args.vcd)
    write_baseline(result, args.output, mode=args.mode)
    print(f"wrote {args.output}: {len(result.violations)} violation(s) recorded ({args.mode} mode)")
    return EXIT_PASS


def _cmd_signals(args: argparse.Namespace) -> int:
    wave = parse_vcd(args.vcd)
    for name, sig in sorted(wave.signals.items()):
        if args.grep and args.grep not in name:
            continue
        print(f"{name}  [{sig.width}]  {len(sig.times)} changes")
    return EXIT_PASS


def _cmd_rules(_: argparse.Namespace) -> int:
    for name, cls in sorted(REGISTRY.items()):
        req = ", ".join(cls.required)
        opt = ", ".join(f"{k}={d!r}" for k, (_, d) in cls.optional.items())
        print(f"{name}  [{cls.category}]")
        print(f"    {cls.description}")
        print(f"    required: {req}")
        if opt:
            print(f"    optional: {opt}")
    return EXIT_PASS


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="wavecheck",
        description="Find timing, handshake and stall bugs in VCD waveforms.")
    p.add_argument("--version", action="version", version=f"wavecheck {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    c = sub.add_parser("check", help="run the rules against a VCD")
    c.add_argument("vcd")
    c.add_argument("-c", "--config", required=True, help="rules file (TOML)")
    c.add_argument("-b", "--baseline", help="only fail on violations not in this baseline")
    c.add_argument("--json", help="write a JSON report here")
    c.add_argument("--junit", help="write a JUnit XML report here")
    c.add_argument("--github", action="store_true",
                   help="emit GitHub Actions annotations and a job summary")
    c.add_argument("--max-shown", type=int, default=20, help="violations listed per rule")
    c.add_argument("-q", "--quiet", action="store_true")
    c.set_defaults(func=_cmd_check)

    b = sub.add_parser("baseline", help="record current violations as accepted")
    b.add_argument("vcd")
    b.add_argument("-c", "--config", required=True)
    b.add_argument("-o", "--output", required=True)
    b.add_argument("--mode", choices=["exact", "count"], default="exact")
    b.set_defaults(func=_cmd_baseline)

    s = sub.add_parser("signals", help="list the signals in a VCD")
    s.add_argument("vcd")
    s.add_argument("--grep", help="only names containing this text")
    s.set_defaults(func=_cmd_signals)

    r = sub.add_parser("rules", help="list the available rule types")
    r.set_defaults(func=_cmd_rules)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except BrokenPipeError:
        # Output piped into `head` or similar; not an error.
        sys.stderr.close()
        return EXIT_PASS
    except (ConfigError, VCDParseError, ValueError, OSError) as exc:
        print(f"wavecheck: error: {exc}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
