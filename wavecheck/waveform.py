"""In-memory waveform model.

A Waveform holds every signal that was parsed out of a VCD file. Each Signal
is stored as two parallel lists: the times it changed and the value it changed
to. Values are kept as lowercase strings so X and Z survive untouched:

    1-bit signal:   "0", "1", "x", "z"
    N-bit vector:   "0101", "x0x1", ... always padded to the declared width

Everything the rules need (value at a time, value just before a clock edge,
number of changes in a window) is answered with binary search or a single
linear merge, so a check over a long simulation stays O(changes + edges).
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from typing import Iterable, Optional

# Multipliers that convert a VCD timescale unit into femtoseconds.
_UNIT_TO_FS = {
    "s": 10**15,
    "ms": 10**12,
    "us": 10**9,
    "ns": 10**6,
    "ps": 10**3,
    "fs": 1,
}


def unit_to_fs(unit: str) -> int:
    try:
        return _UNIT_TO_FS[unit.lower()]
    except KeyError as exc:
        raise ValueError(f"unknown timescale unit {unit!r}") from exc


def to_int(value: str) -> Optional[int]:
    """Convert a stored value to an int, or None if any bit is X or Z."""
    if not value or any(c in "xz" for c in value):
        return None
    return int(value, 2)


def is_unknown(value: str) -> bool:
    return any(c in "xz" for c in value)


def truthy(value: str) -> Optional[bool]:
    """Verilog-style truth: nonzero is true. Unknown bits give None."""
    as_int = to_int(value)
    if as_int is None:
        # A vector with a known 1 somewhere is still true, like Verilog's
        # logical reduction. Anything else with X/Z is unknown.
        return True if "1" in value else None
    return as_int != 0


@dataclass
class Signal:
    name: str
    width: int
    kind: str = "wire"
    ident: str = ""  # VCD identifier code; nets that share one are the same wire
    times: list[int] = field(default_factory=list)
    values: list[str] = field(default_factory=list)

    def append(self, time: int, value: str) -> None:
        """Record a change. Repeated identical values are dropped so that the
        change list only contains real transitions."""
        if self.values and self.values[-1] == value:
            return
        if self.times and self.times[-1] == time:
            # Two dumps in the same timestep: the later one wins.
            self.values[-1] = value
            if len(self.values) > 1 and self.values[-2] == value:
                self.times.pop()
                self.values.pop()
            return
        self.times.append(time)
        self.values.append(value)

    @property
    def unknown(self) -> str:
        return "x" * self.width

    def value_at(self, time: int) -> str:
        """Value after all changes at `time` have been applied."""
        idx = bisect_right(self.times, time) - 1
        return self.values[idx] if idx >= 0 else self.unknown

    def value_before(self, time: int) -> str:
        """Value just before `time`. This is what a flip-flop clocked at
        `time` actually samples, because registers driven by that same edge
        update in the same timestep."""
        idx = bisect_left(self.times, time) - 1
        return self.values[idx] if idx >= 0 else self.unknown

    def changes_in(self, start: int, end: int) -> int:
        """Number of transitions with start <= t < end."""
        return bisect_left(self.times, end) - bisect_left(self.times, start)

    def change_times_in(self, start: int, end: int) -> list[int]:
        return self.times[bisect_left(self.times, start):bisect_left(self.times, end)]

    def sample(self, edges: Iterable[int]) -> list[str]:
        """Sample the signal just before each edge in one linear pass."""
        out: list[str] = []
        idx = -1
        n = len(self.times)
        for edge in edges:
            while idx + 1 < n and self.times[idx + 1] < edge:
                idx += 1
            out.append(self.values[idx] if idx >= 0 else self.unknown)
        return out


class SignalNotFound(KeyError):
    pass


@dataclass
class Waveform:
    signals: dict[str, Signal] = field(default_factory=dict)
    timescale_fs: int = 10**6  # default 1 ns
    end_time: int = 0
    date: str = ""
    version: str = ""

    def find(self, name: str) -> Signal:
        """Look a signal up by full hierarchical name, or by any unique
        dotted suffix. `dut.valid` matches `tb.dut.valid`; a bare `valid`
        works too as long as only one signal ends with it."""
        if name in self.signals:
            return self.signals[name]
        matches = [
            sig for full, sig in self.signals.items()
            if full.endswith("." + name)
        ]
        if len(matches) == 1:
            return matches[0]
        if matches and len({m.ident for m in matches}) == 1 and matches[0].ident:
            # e.g. tb.valid and tb.dut.valid: one net seen through a port.
            return min(matches, key=lambda m: m.name.count("."))
        if not matches:
            leaf = name.split(".")[-1]
            hints = sorted(f for f in self.signals if f.split(".")[-1] == leaf)
            hint = f" (did you mean one of: {', '.join(hints[:5])})" if hints else ""
            raise SignalNotFound(f"signal {name!r} not in waveform{hint}")
        names = ", ".join(sorted(m.name for m in matches)[:5])
        raise SignalNotFound(f"signal {name!r} is ambiguous: {names}")

    def edges(self, clock: Signal, edge: str = "posedge") -> list[int]:
        """Times of the requested clock edge. Follows Verilog semantics, so a
        0->x->1 sequence still counts as a rising edge at the time it hits 1."""
        if clock.width != 1:
            raise ValueError(f"clock {clock.name} must be 1 bit wide")
        want = "1" if edge == "posedge" else "0"
        if edge not in ("posedge", "negedge"):
            raise ValueError("edge must be 'posedge' or 'negedge'")
        out = []
        prev = "x"
        for t, v in zip(clock.times, clock.values):
            if v == want and prev != want:
                # Ignore the very first assignment out of the initial x state:
                # a clock that starts at 1 has not had an edge yet.
                if prev != "x" or t != 0:
                    out.append(t)
            prev = v
        return out

    def time_ns(self, time: int) -> float:
        return time * self.timescale_fs / 10**6

    def fmt_time(self, time: int) -> str:
        """Human-readable time in ns without scientific notation."""
        text = f"{self.time_ns(time):.3f}".rstrip("0").rstrip(".")
        return f"{text} ns"
