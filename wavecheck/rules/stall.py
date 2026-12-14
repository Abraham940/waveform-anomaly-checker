"""Liveness-style checks: things that should not stay stuck.

  stall    : a stall/busy/backpressure signal held asserted too long
  progress : a value that should keep moving (PC, retire counter, FIFO
             pointer) sitting unchanged too long, i.e. a hang or deadlock
  no_x     : signals that must never be X/Z after reset, optionally only
             while a qualifier (like valid) is high
"""

from __future__ import annotations

from typing import Iterator

from ..waveform import is_unknown
from .base import ConfigError, Context, Rule, Violation, episodes, positive, register
from .handshake import fmt


@register
class StallRule(Rule):
    type_name = "stall"
    category = "stall"
    description = "`signal` may not stay asserted for more than max_cycles in a row"
    required = {"signal": str, "max_cycles": int}
    optional = {"level": (int, 1)}

    def validate(self) -> None:
        positive(self, "max_cycles")
        if self.level not in (0, 1):
            raise ConfigError(f"rule {self.name!r}: level must be 0 or 1")

    def uses(self) -> list[str]:
        return [self.signal]

    def check(self, ctx: Context) -> Iterator[Violation]:
        want = bool(self.level)
        truth = ctx.truth(self.signal)
        flags = [ctx.active[k] and truth[k] is want for k in range(len(truth))]
        for start, length in episodes(flags):
            if length > self.max_cycles:
                still = start + length == len(flags)
                tail = " and was still asserted when the simulation ended" if still else ""
                yield self.violation(
                    ctx, "stall", start + self.max_cycles,
                    f"{self.signal} held for {length} cycles from cycle {start} "
                    f"(limit {self.max_cycles}){tail}", (self.signal,))


@register
class ProgressRule(Rule):
    type_name = "progress"
    category = "stall"
    description = ("`signal` must change at least once every max_cycles cycles while "
                   "`enable` is high (catches hangs and deadlocks)")
    required = {"signal": str, "max_cycles": int}
    optional = {"enable": (str, None)}

    def validate(self) -> None:
        positive(self, "max_cycles")

    def uses(self) -> list[str]:
        return [self.signal] + ([self.enable] if self.enable else [])

    def check(self, ctx: Context) -> Iterator[Violation]:
        values = ctx.sample(self.signal)
        enable = ctx.truth(self.enable) if self.enable else None
        sigs = tuple(self.uses())
        since = -1          # cycle where the current unchanged stretch began
        reported = False
        for k in range(len(values)):
            counting = ctx.active[k] and (enable is None or enable[k] is not False)
            if not counting:
                since, reported = -1, False
                continue
            if since < 0 or values[k] != values[since]:
                since, reported = k, False
                continue
            stuck = k - since
            if stuck >= self.max_cycles and not reported:
                reported = True
                yield self.violation(
                    ctx, "no_progress", k,
                    f"{self.signal} stuck at {fmt(values[k])} for {stuck} cycles since "
                    f"cycle {since} (limit {self.max_cycles}): possible hang", sigs)


@register
class NoXRule(Rule):
    type_name = "no_x"
    category = "x"
    description = "listed signals must not contain X/Z bits after reset (optionally only when `when` is high)"
    required = {"signals": list}
    optional = {"when": (str, None)}

    def uses(self) -> list[str]:
        return list(self.signals) + ([self.when] if self.when else [])

    def check(self, ctx: Context) -> Iterator[Violation]:
        qualifier = ctx.truth(self.when) if self.when else None
        for name in self.signals:
            values = ctx.sample(name)
            flags = [
                ctx.active[k]
                and (qualifier is None or qualifier[k] is not False)
                and is_unknown(values[k])
                for k in range(len(values))
            ]
            for start, length in episodes(flags):
                cond = f" while {self.when} was high" if self.when else ""
                yield self.violation(
                    ctx, "unknown", start,
                    f"{ctx.signal(name).name} = {fmt(values[start])} for {length} cycle(s){cond}",
                    (name,))

