"""valid/ready handshake checks (AXI-stream style).

Protocol being enforced, sampled on each active clock edge k:

  * A transfer happens on cycle k when valid[k] and ready[k] are both 1.
  * Once valid is high and the transfer has not happened, valid must stay
    high on the next cycle (no withdrawing a request).          -> valid_dropped
  * While waiting, every payload signal must hold its value.    -> payload_changed
  * valid and ready must never be X/Z once out of reset.        -> valid_unknown / ready_unknown
  * Payload must be fully known on the cycle it is transferred. -> payload_unknown
  * If max_wait is set, valid waiting more than max_wait cycles
    for ready is reported as a stall.                           -> stall
"""

from __future__ import annotations

from typing import Iterator

from ..waveform import is_unknown, to_int
from .base import Context, Rule, Violation, positive, register


def fmt(value: str) -> str:
    as_int = to_int(value)
    if as_int is None:
        if set(value) == {"x"}:
            return "X" if len(value) == 1 else f"all X ({len(value)} bits)"
        if set(value) == {"z"}:
            return "Z" if len(value) == 1 else f"all Z ({len(value)} bits)"
        return f"'b{value}"
    return f"0x{as_int:x}" if len(value) > 1 else str(as_int)


@register
class HandshakeRule(Rule):
    type_name = "handshake"
    category = "handshake"
    description = ("valid/ready protocol: valid must hold until ready, payload must be "
                   "stable while waiting, optional stall limit via max_wait")
    required = {"valid": str, "ready": str}
    optional = {"payload": (list, []), "max_wait": (int, None)}

    def validate(self) -> None:
        positive(self, "max_wait")

    def uses(self) -> list[str]:
        return [self.valid, self.ready, *self.payload]

    def check(self, ctx: Context) -> Iterator[Violation]:
        valid = ctx.truth(self.valid)
        ready = ctx.truth(self.ready)
        payload = [(p, ctx.sample(p)) for p in self.payload]
        vr = (self.valid, self.ready)

        waiting = False          # valid was high without ready on the previous cycle
        wait_start = -1          # first cycle of the current wait
        stall_reported = False

        for k in range(len(ctx.edges)):
            if not ctx.active[k]:
                waiting, wait_start, stall_reported = False, -1, False
                continue

            v, r = valid[k], ready[k]
            if v is None:
                yield self.violation(ctx, "valid_unknown", k,
                                     f"{self.valid} is X/Z outside reset", (self.valid,))
                waiting, wait_start, stall_reported = False, -1, False
                continue

            if waiting:
                if not v:
                    yield self.violation(
                        ctx, "valid_dropped", k,
                        f"{self.valid} deasserted before {self.ready} accepted the "
                        f"request raised at cycle {wait_start}", vr)
                else:
                    for name, values in payload:
                        if values[k] != values[k - 1]:
                            yield self.violation(
                                ctx, "payload_changed", k,
                                f"{name} changed {fmt(values[k - 1])} -> {fmt(values[k])} "
                                f"while {self.valid} was waiting for {self.ready}",
                                (*vr, name))

            if v and r is None:
                yield self.violation(ctx, "ready_unknown", k,
                                     f"{self.ready} is X/Z while {self.valid} is high",
                                     (self.ready,))

            if v and r:
                for name, values in payload:
                    if is_unknown(values[k]):
                        yield self.violation(
                            ctx, "payload_unknown", k,
                            f"{name} = {fmt(values[k])} has X/Z bits on a transfer",
                            (*vr, name))

            if v and not r:
                if not waiting:
                    wait_start = k
                waited = k - wait_start + 1
                if self.max_wait is not None and waited > self.max_wait and not stall_reported:
                    yield self.violation(
                        ctx, "stall", k,
                        f"{self.valid} has waited {waited} cycles for {self.ready} "
                        f"(limit {self.max_wait}, waiting since cycle {wait_start})",
                        vr, category="stall")
                    stall_reported = True
                waiting = True
            else:
                waiting, wait_start, stall_reported = False, -1, False
