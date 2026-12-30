"""Output formats: terminal text, JSON, JUnit XML (for CI test tabs), GitHub
Actions annotations, and a Markdown job summary."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Union
from xml.etree import ElementTree as ET

from .baseline import Comparison
from .engine import Result


def write_text(path: Union[str, Path], text: str) -> None:
    """Write a report, creating its folder first. Build folders are normally
    git-ignored, so on a fresh CI checkout they do not exist yet."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _counts(items) -> Counter:
    return Counter(v.rule for v in items)


def text_report(result: Result, cmp: Comparison, max_shown: int = 20, color: bool = False) -> str:
    red = "\033[31m" if color else ""
    green = "\033[32m" if color else ""
    dim = "\033[2m" if color else ""
    reset = "\033[0m" if color else ""

    lines = []
    lines.append(f"wavecheck: {result.vcd or '<waveform>'}")
    lines.append(f"  clock {result.config.clock} ({result.config.edge}), "
                 f"{result.cycles} cycles, {result.active_cycles} checked after reset")
    lines.append("")

    total = _counts(result.violations)
    new = _counts(cmp.new)
    width = max([len(r.name) for r in result.config.rules] + [4])
    lines.append(f"  {'rule'.ljust(width)}  {'type'.ljust(10)}  {'found':>5}  {'new':>5}")
    for rule in result.config.rules:
        n_new = new[rule.name]
        mark = f"{red}FAIL{reset}" if n_new else f"{green}ok{reset}"
        lines.append(f"  {rule.name.ljust(width)}  {rule.type_name.ljust(10)}  "
                     f"{total[rule.name]:>5}  {n_new:>5}  {mark}")
    lines.append("")

    if cmp.new:
        lines.append(f"{red}New violations:{reset}")
        shown = Counter()
        hidden = Counter()
        for v in cmp.new:
            if shown[v.rule] >= max_shown:
                hidden[v.rule] += 1
                continue
            shown[v.rule] += 1
            t = result.wave.fmt_time(v.time)
            lines.append(f"  [{v.category}] {v.rule} {v.check} @ cycle {v.cycle} ({t})")
            lines.append(f"      {v.message}")
        for rule, n in hidden.items():
            lines.append(f"  {dim}... {n} more from {rule} (raise --max-shown to see them){reset}")
        lines.append("")
    if cmp.known:
        lines.append(f"{dim}{len(cmp.known)} known violation(s) matched the baseline.{reset}")
    if cmp.fixed:
        lines.append(f"{green}{len(cmp.fixed)} baselined violation(s) no longer occur "
                     f"(update the baseline to lock that in):{reset}")
        for key in cmp.fixed[:max_shown]:
            lines.append(f"  {key}")
    verdict = (f"{red}FAIL: {len(cmp.new)} new violation(s){reset}" if cmp.new
               else f"{green}PASS{reset}")
    lines.append(verdict)
    return "\n".join(lines) + "\n"


def json_report(result: Result, cmp: Comparison) -> str:
    new_keys = {id(v) for v in cmp.new}
    return json.dumps({
        "vcd": result.vcd,
        "config": result.config.source,
        "clock": result.config.clock,
        "cycles": result.cycles,
        "active_cycles": result.active_cycles,
        "passed": cmp.passed,
        "summary": {
            "total": len(result.violations),
            "new": len(cmp.new),
            "known": len(cmp.known),
            "fixed": len(cmp.fixed),
        },
        "violations": [dict(v.to_dict(), new=id(v) in new_keys,
                            time_ns=result.wave.time_ns(v.time))
                       for v in result.violations],
        "fixed": cmp.fixed,
    }, indent=2) + "\n"


def junit_report(result: Result, cmp: Comparison) -> str:
    """One testcase per rule; a rule fails if it produced new violations."""
    new_by_rule: dict[str, list] = {r.name: [] for r in result.config.rules}
    for v in cmp.new:
        new_by_rule[v.rule].append(v)
    suite = ET.Element("testsuite", name="wavecheck",
                       tests=str(len(result.config.rules)),
                       failures=str(sum(1 for vs in new_by_rule.values() if vs)))
    for rule in result.config.rules:
        case = ET.SubElement(suite, "testcase", classname=f"wavecheck.{rule.type_name}",
                             name=rule.name)
        vs = new_by_rule[rule.name]
        if vs:
            fail = ET.SubElement(case, "failure",
                                 message=f"{len(vs)} new violation(s)", type=rule.category)
            fail.text = "\n".join(
                f"{v.check} @ cycle {v.cycle}: {v.message}" for v in vs)
    ET.indent(suite)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(suite, encoding="unicode") + "\n"


def _gh_escape(s: str, prop: bool = False) -> str:
    s = s.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    if prop:
        s = s.replace(":", "%3A").replace(",", "%2C")
    return s


def github_annotations(result: Result, cmp: Comparison, limit: int = 50) -> str:
    """GitHub shows at most 10 error annotations per step, so keep it short
    and put the full list in the job summary."""
    out = []
    for v in cmp.new[:limit]:
        title = _gh_escape(f"wavecheck {v.rule}: {v.check}", prop=True)
        t = result.wave.fmt_time(v.time)
        out.append(f"::error title={title}::"
                   + _gh_escape(f"cycle {v.cycle} ({t}): {v.message}"))
    for key in cmp.fixed[:limit]:
        out.append("::notice title=wavecheck baseline::" + _gh_escape(f"no longer occurs: {key}"))
    return "\n".join(out) + ("\n" if out else "")


def markdown_summary(result: Result, cmp: Comparison, max_rows: int = 100) -> str:
    total = _counts(result.violations)
    new = _counts(cmp.new)
    status = "Passed" if cmp.passed else f"Failed: {len(cmp.new)} new violation(s)"
    md = [f"### wavecheck: {status}", "",
          f"`{result.vcd}`: {result.cycles} cycles, {result.active_cycles} checked after reset", "",
          "| rule | type | found | new |", "|---|---|---:|---:|"]
    for rule in result.config.rules:
        flag = " :x:" if new[rule.name] else ""
        md.append(f"| {rule.name} | {rule.type_name} | {total[rule.name]} | {new[rule.name]}{flag} |")
    if cmp.new:
        md += ["", "| cycle | time | rule | check | message |", "|---:|---:|---|---|---|"]
        for v in cmp.new[:max_rows]:
            msg = v.message.replace("|", "\\|")
            md.append(f"| {v.cycle} | {result.wave.fmt_time(v.time)} | {v.rule} | "
                      f"`{v.check}` | {msg} |")
        if len(cmp.new) > max_rows:
            md.append(f"\n{len(cmp.new) - max_rows} more not shown; see the JSON artifact.")
    if cmp.fixed:
        md += ["", f"{len(cmp.fixed)} baselined violation(s) no longer occur."]
    return "\n".join(md) + "\n"
