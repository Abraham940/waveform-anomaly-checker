"""Glue: parse the VCD, find clock edges, work out which cycles are out of
reset, run every rule, and collect the violations in cycle order."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Union

from .config import Config
from .rules import ConfigError, Context, Violation
from .vcd import parse_vcd
from .waveform import SignalNotFound, Waveform, truthy


@dataclass
class Result:
    violations: list[Violation]
    cycles: int
    active_cycles: int
    config: Config
    wave: Waveform
    vcd: str = ""

    def by_rule(self) -> dict[str, list[Violation]]:
        out: dict[str, list[Violation]] = {r.name: [] for r in self.config.rules}
        for v in self.violations:
            out[v.rule].append(v)
        return out


def active_mask(cfg: Config, wave: Waveform, edges: list[int]) -> list[bool]:
    """True on cycles where checks should run. A cycle is inactive while the
    reset input is at its active level (or unknown, which in practice means
    the testbench has not driven it yet), plus `holdoff` cycles after."""
    if not cfg.reset:
        return [True] * len(edges)
    rst = wave.find(cfg.reset)
    in_reset_level = bool(cfg.reset_active)
    mask = []
    cooldown = 0
    for value in rst.sample(edges):
        t = truthy(value)
        if t is None or t is in_reset_level:
            cooldown = cfg.holdoff
            mask.append(False)
        elif cooldown > 0:
            cooldown -= 1
            mask.append(False)
        else:
            mask.append(True)
    return mask


def run_checks(cfg: Config, wave: Waveform, vcd: str = "") -> Result:
    try:
        clock = wave.find(cfg.clock)
        edges = wave.edges(clock, cfg.edge)
        if not edges:
            raise ConfigError(f"clock {clock.name} has no {cfg.edge} edges in the dump")
        ctx = Context(wave=wave, clock=clock, edges=edges,
                      active=active_mask(cfg, wave, edges))
        violations: list[Violation] = []
        for rule in cfg.rules:
            violations.extend(rule.check(ctx))
    except SignalNotFound as exc:
        raise ConfigError(str(exc.args[0])) from None
    violations.sort(key=lambda v: (v.cycle, v.rule, v.check))
    return Result(
        violations=violations,
        cycles=len(edges),
        active_cycles=sum(ctx.active),
        config=cfg,
        wave=wave,
        vcd=vcd,
    )


def check_file(cfg: Config, vcd_path: Union[str, Path]) -> Result:
    """Parse only the signals the rules reference, then run the checks."""
    try:
        wave = parse_vcd(vcd_path, keep=cfg.required_signals())
    except SignalNotFound as exc:
        raise ConfigError(f"{vcd_path}: {exc.args[0]}") from None
    return run_checks(cfg, wave, vcd=str(vcd_path))
