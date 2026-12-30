"""Baselines let CI fail only on *new* violations.

A real design usually has a few known, accepted issues. You record them once
(`wavecheck baseline`), commit the JSON, and from then on the regression
passes as long as nothing new shows up, and tells you when something you
baselined has been fixed so you can tighten the baseline.

Two modes:
  exact : matches violations by rule, check and cycle. Strict; any change
          in timing shows up as new. Best for deterministic sims.
  count : matches by rule and check only, comparing counts. Tolerates
          timing shifts (e.g. after a pipeline change moves events by a
          cycle) but cannot tell which specific occurrence is new.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Union

from .engine import Result
from .rules import Violation

FORMAT_VERSION = 1


@dataclass
class Baseline:
    mode: str = "exact"
    keys: Counter = field(default_factory=Counter)


@dataclass
class Comparison:
    new: list[Violation]
    known: list[Violation]
    fixed: list[str]           # keys (or group names) that disappeared

    @property
    def passed(self) -> bool:
        return not self.new


def _group(v: Violation) -> str:
    return f"{v.rule}:{v.check}"


def make_baseline(result: Result, mode: str = "exact") -> dict:
    if mode not in ("exact", "count"):
        raise ValueError("mode must be 'exact' or 'count'")
    if mode == "exact":
        entries = sorted(v.key for v in result.violations)
    else:
        entries = dict(sorted(Counter(_group(v) for v in result.violations).items()))
    return {"version": FORMAT_VERSION, "mode": mode, "violations": entries}


def write_baseline(result: Result, path: Union[str, Path], mode: str = "exact") -> dict:
    data = make_baseline(result, mode)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return data


def load_baseline(path: Union[str, Path]) -> Baseline:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("version") != FORMAT_VERSION:
        raise ValueError(f"{path}: unsupported baseline version {data.get('version')!r}")
    mode = data.get("mode", "exact")
    raw = data.get("violations", [])
    if mode == "exact":
        return Baseline(mode, Counter(raw))
    if mode == "count":
        return Baseline(mode, Counter({k: int(n) for k, n in raw.items()}))
    raise ValueError(f"{path}: unknown baseline mode {mode!r}")


def compare(result: Result, baseline: Baseline | None) -> Comparison:
    if baseline is None:
        return Comparison(new=list(result.violations), known=[], fixed=[])

    remaining = Counter(baseline.keys)
    new: list[Violation] = []
    known: list[Violation] = []
    for v in result.violations:
        k = v.key if baseline.mode == "exact" else _group(v)
        if remaining[k] > 0:
            remaining[k] -= 1
            known.append(v)
        else:
            new.append(v)
    if baseline.mode == "exact":
        fixed = sorted(k for k, n in remaining.items() for _ in range(n))
    else:
        fixed = sorted(f"{k} (down by {n})" for k, n in remaining.items() if n > 0)
    return Comparison(new=new, known=known, fixed=fixed)
