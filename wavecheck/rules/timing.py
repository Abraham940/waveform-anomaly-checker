"""Cycle-level timing checks.

These are the checks you would otherwise write as SVA properties like
`req |-> ##[1:8] ack`, applied after the fact to a dumped waveform:

  latency : every `start` must see an `end` within [min_cycles, max_cycles]
  pulse   : a strobe must stay asserted for [min_cycles, max_cycles]
  glitch  : a signal may change at most `max_changes` times per clock period,
            and with aligned = true it may only change exactly on the edge
"""

from __future__ import annotations

from collections import deque
from typing import Iterator

from .base import ConfigError, Context, Rule, Violation, episodes, positive, register


@register
class LatencyRule(Rule):
    type_name = "latency"
    category = "timing"
    description = ("every cycle where `start` is high must be answered by `end` within "
                   "[min_cycles, max_cycles]; responses match requests in FIFO order. "
                   "start/end may be lists, meaning all of them high (e.g. valid and ready)")
    required = {"start": list, "end": list, "max_cycles": int}
    optional = {"min_cycles": (int, 1), "max_outstanding": (int, None),
                "same_cycle": (bool, False)}

    def validate(self) -> None:
        positive(self, "max_cycles")
        positive(self, "min_cycles", allow_zero=True)
        positive(self, "max_outstanding")
        if self.min_cycles > self.max_cycles:
            raise ConfigError(f"rule {self.name!r}: min_cycles > max_cycles")
        if self.min_cycles == 0 and not self.same_cycle:
            raise ConfigError(f"rule {self.name!r}: min_cycles = 0 needs same_cycle = true")

    def uses(self) -> list[str]:
        return [*self.start, *self.end]

    def check(self, ctx: Context) -> Iterator[Violation]:
        start = ctx.all_true(self.start)
        end = ctx.all_true(self.end)
        sigs = tuple(self.uses())
        s_name = " & ".join(self.start)
        e_name = " & ".join(self.end)
        # Each entry: [cycle the request started, already reported as late?]
        pending: deque[list] = deque()

        def take_start(k: int) -> Iterator[Violation]:
            pending.append([k, False])
            if self.max_outstanding is not None and len(pending) > self.max_outstanding:
                yield self.violation(
                    ctx, "too_many_outstanding", k,
                    f"{len(pending)} requests outstanding on {s_name} "
                    f"(limit {self.max_outstanding})", sigs)

        def take_end(k: int) -> Iterator[Violation]:
            if not pending:
                yield self.violation(ctx, "end_without_start", k,
                                     f"{e_name} fired with no outstanding {s_name}", sigs)
                return
            k0, reported = pending.popleft()
            latency = k - k0
            if latency < self.min_cycles:
                yield self.violation(
                    ctx, "too_fast", k,
                    f"{e_name} arrived {latency} cycle(s) after {s_name} at cycle {k0} "
                    f"(minimum {self.min_cycles})", sigs)

        for k in range(len(ctx.edges)):
            if not ctx.active[k]:
                pending.clear()
                continue
            if self.same_cycle:
                if start[k]:
                    yield from take_start(k)
                if end[k]:
                    yield from take_end(k)
            else:
                if end[k]:
                    yield from take_end(k)
                if start[k]:
                    yield from take_start(k)
            for entry in pending:
                k0, reported = entry
                if k - k0 <= self.max_cycles:
                    break  # FIFO: everything behind this one is younger
                if not reported:
                    entry[1] = True
                    yield self.violation(
                        ctx, "timeout", k,
                        f"no {e_name} within {self.max_cycles} cycles of {s_name} "
                        f"at cycle {k0}", sigs)


@register
class PulseRule(Rule):
    type_name = "pulse"
    category = "timing"
    description = "an asserted run of `signal` must last between min_cycles and max_cycles"
    required = {"signal": str}
    optional = {"min_cycles": (int, 1), "max_cycles": (int, None), "level": (int, 1)}

    def validate(self) -> None:
        positive(self, "min_cycles")
        positive(self, "max_cycles")
        if self.level not in (0, 1):
            raise ConfigError(f"rule {self.name!r}: level must be 0 or 1")
        if self.max_cycles is not None and self.min_cycles > self.max_cycles:
            raise ConfigError(f"rule {self.name!r}: min_cycles > max_cycles")

    def uses(self) -> list[str]:
        return [self.signal]

    def check(self, ctx: Context) -> Iterator[Violation]:
        want = bool(self.level)
        truth = ctx.truth(self.signal)
        flags = [ctx.active[k] and truth[k] is want for k in range(len(truth))]
        last = len(flags)
        for start, length in episodes(flags):
            ran_off_end = start + length == last
            if length < self.min_cycles and not ran_off_end:
                yield self.violation(
                    ctx, "too_short", start,
                    f"{self.signal} asserted for {length} cycle(s), minimum {self.min_cycles}",
                    (self.signal,))
            if self.max_cycles is not None and length > self.max_cycles:
                yield self.violation(
                    ctx, "too_long", start + self.max_cycles,
                    f"{self.signal} asserted for {length}{'+' if ran_off_end else ''} cycles "
                    f"starting at cycle {start}, maximum {self.max_cycles}",
                    (self.signal,))


@register
class GlitchRule(Rule):
    type_name = "glitch"
    category = "timing"
    description = ("a signal may change at most max_changes times per clock period; "
                   "aligned = true also requires every change to land on the clock edge")
    required = {"signals": list}
    optional = {"max_changes": (int, 1), "aligned": (bool, False)}

    def validate(self) -> None:
        positive(self, "max_changes")

    def uses(self) -> list[str]:
        return list(self.signals)

    def check(self, ctx: Context) -> Iterator[Violation]:
        edges = ctx.edges
        for name in self.signals:
            sig = ctx.signal(name)
            for k in range(len(edges) - 1):
                if not ctx.active[k]:
                    continue
                lo, hi = edges[k], edges[k + 1]
                count = sig.changes_in(lo, hi)
                if count > self.max_changes:
                    times = sig.change_times_in(lo, hi)
                    shown = ", ".join(ctx.wave.fmt_time(t) for t in times[:6])
                    yield self.violation(
                        ctx, "glitch", k,
                        f"{sig.name} changed {count} times in one clock period ({shown})",
                        (sig.name,))
                elif self.aligned and count:
                    off = [t for t in sig.change_times_in(lo, hi) if t != lo]
                    if off:
                        yield self.violation(
                            ctx, "unaligned", k,
                            f"{sig.name} changed at {ctx.wave.fmt_time(off[0])}, "
                            f"between clock edges at {ctx.wave.fmt_time(lo)} and "
                            f"{ctx.wave.fmt_time(hi)}", (sig.name,))
