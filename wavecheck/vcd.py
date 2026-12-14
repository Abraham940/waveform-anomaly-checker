"""Streaming VCD (IEEE 1364 Value Change Dump) parser.

No third-party dependencies. The file is read line by line, so memory use is
bounded by the number of changes on the signals you actually keep, not by the
size of the file. Pass `keep=[...]` to only store the signals your rules use;
on a big CPU dump that is usually a tiny fraction of the file.

Supported:
  * $timescale, $scope/$upscope (any scope type), $var, $enddefinitions
  * $dumpvars / $dumpall / $dumpon / $dumpoff blocks (treated as changes)
  * scalar changes (0!, 1!, x!, z!), vector changes (b1010 !), reals (r1.5 !)
  * several $var lines sharing one identifier code (aliased nets)
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable, Iterator, Optional, Union

from .waveform import Signal, Waveform, unit_to_fs


class VCDParseError(ValueError):
    def __init__(self, msg: str, line: int = 0):
        super().__init__(f"line {line}: {msg}" if line else msg)
        self.line = line


_TIMESCALE_RE = re.compile(r"^\s*(1|10|100)\s*([munpf]?s)\s*$", re.IGNORECASE)
_RANGE_RE = re.compile(r"^\[\s*-?\d+\s*:\s*-?\d+\s*\]$")
_SKIP_KEYWORDS = {"$dumpvars", "$dumpall", "$dumpon", "$dumpoff", "$end"}


def _tokens(lines: Iterable[str]) -> Iterator[tuple[int, str]]:
    for lineno, line in enumerate(lines, start=1):
        for tok in line.split():
            yield lineno, tok


def _extend(bits: str, width: int) -> str:
    """Left-extend a vector value the way the VCD spec says: pad with 0
    unless the leftmost bit is x or z, in which case pad with that."""
    bits = bits.lower()
    if len(bits) >= width:
        return bits[-width:]
    pad = bits[0] if bits[0] in "xz" else "0"
    return pad * (width - len(bits)) + bits


def _clean_reference(ref: str, rest: list[str]) -> str:
    """Strip a [msb:lsb] range from a $var reference. A single-bit select
    like bus[3] is kept because it names one specific bit."""
    if rest and _RANGE_RE.match(rest[0]):
        return ref
    m = re.match(r"^(.*?)(\[[^\]]*\])$", ref)
    if m and ":" in m.group(2):
        return m.group(1)
    return ref


def parse_vcd(
    source: Union[str, Path, Iterable[str]],
    keep: Optional[Iterable[str]] = None,
) -> Waveform:
    """Parse a VCD file (path) or any iterable of lines.

    keep: optional list of signal names (full or unique suffix). When given,
    only those signals store value changes; the rest are dropped after the
    header is read.
    """
    if isinstance(source, (str, Path)):
        with open(source, "r", encoding="utf-8", errors="replace") as fh:
            return _parse(fh, keep)
    return _parse(source, keep)


def _parse(lines: Iterable[str], keep: Optional[Iterable[str]]) -> Waveform:
    wave = Waveform()
    by_id: dict[str, list[Signal]] = {}
    scope: list[str] = []
    toks = _tokens(lines)

    def block(first_line: int) -> list[str]:
        out = []
        for _, t in toks:
            if t == "$end":
                return out
            out.append(t)
        raise VCDParseError("unterminated header block", first_line)

    # ---- header ----
    for lineno, tok in toks:
        if tok == "$enddefinitions":
            block(lineno)
            break
        if tok == "$timescale":
            text = " ".join(block(lineno))
            m = _TIMESCALE_RE.match(text)
            if not m:
                raise VCDParseError(f"bad $timescale {text!r}", lineno)
            wave.timescale_fs = int(m.group(1)) * unit_to_fs(m.group(2))
        elif tok == "$scope":
            body = block(lineno)
            if len(body) < 2:
                raise VCDParseError("bad $scope", lineno)
            scope.append(body[1])
        elif tok == "$upscope":
            block(lineno)
            if not scope:
                raise VCDParseError("$upscope without matching $scope", lineno)
            scope.pop()
        elif tok == "$var":
            body = block(lineno)
            if len(body) < 4:
                raise VCDParseError("bad $var", lineno)
            kind, width_s, ident, ref = body[0], body[1], body[2], body[3]
            try:
                width = int(width_s)
            except ValueError:
                raise VCDParseError(f"bad $var width {width_s!r}", lineno) from None
            name = ".".join(scope + [_clean_reference(ref, body[4:])])
            sig = wave.signals.get(name)
            if sig is None:
                sig = Signal(name=name, width=width, kind=kind, ident=ident)
                wave.signals[name] = sig
            by_id.setdefault(ident, []).append(sig)
        elif tok == "$date":
            wave.date = " ".join(block(lineno))
        elif tok == "$version":
            wave.version = " ".join(block(lineno))
        elif tok in ("$comment",):
            block(lineno)
        elif tok.startswith("$"):
            # Unknown header section: skip it rather than fail.
            block(lineno)
        else:
            raise VCDParseError(f"unexpected token {tok!r} in header", lineno)
    else:
        raise VCDParseError("missing $enddefinitions")

    # Decide which identifier codes we actually store.
    if keep is not None:
        wanted = {id(wave.find(n)) for n in keep}
        by_id = {
            ident: [s for s in sigs if id(s) in wanted]
            for ident, sigs in by_id.items()
        }
        by_id = {k: v for k, v in by_id.items() if v}
        kept = {s.name for sigs in by_id.values() for s in sigs}
        wave.signals = {n: s for n, s in wave.signals.items() if n in kept}

    # ---- value changes ----
    time = 0
    pending_vector: Optional[str] = None
    pending_line = 0
    for lineno, tok in toks:
        if pending_vector is not None:
            for sig in by_id.get(tok, ()):
                sig.append(time, _extend(pending_vector, sig.width))
            pending_vector = None
            continue
        c = tok[0]
        if c == "#":
            try:
                new_time = int(tok[1:])
            except ValueError:
                raise VCDParseError(f"bad timestamp {tok!r}", lineno) from None
            if new_time < time:
                raise VCDParseError(f"time went backwards ({new_time} < {time})", lineno)
            time = new_time
        elif c in "01xzXZ":
            value = c.lower()
            for sig in by_id.get(tok[1:], ()):
                sig.append(time, _extend(value, sig.width) if sig.width > 1 else value)
        elif c in "bB":
            pending_vector = tok[1:]
            pending_line = lineno
            if not pending_vector or any(ch not in "01xzXZ" for ch in pending_vector):
                raise VCDParseError(f"bad vector value {tok!r}", lineno)
        elif c in "rR":
            pending_vector = None
            # Reals are rare in RTL dumps; read the id and store as text.
            try:
                _, ident = next(toks)
            except StopIteration:
                raise VCDParseError("real value with no identifier", lineno) from None
            for sig in by_id.get(ident, ()):
                sig.append(time, tok[1:])
        elif c in "sS":
            next(toks, None)  # GTKWave string extension, ignored
        elif tok in _SKIP_KEYWORDS:
            continue
        elif tok == "$comment":
            for _, t in toks:
                if t == "$end":
                    break
        else:
            raise VCDParseError(f"unexpected token {tok!r}", lineno)

    if pending_vector is not None:
        raise VCDParseError("vector value with no identifier", pending_line)
    wave.end_time = time
    return wave
