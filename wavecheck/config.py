"""Load a rules file (TOML) into a Config.

Example:

    [clock]
    signal = "tb.dut.clk"
    edge = "posedge"          # optional, default posedge

    [reset]                   # optional
    signal = "tb.dut.rst_n"
    active = 0                # level that means "in reset"
    holdoff = 2               # extra cycles to ignore after reset releases

    [[rules]]
    type = "handshake"
    name = "imem"
    valid = "dut.imem_valid"
    ready = "dut.imem_ready"
    payload = ["dut.imem_addr"]
    max_wait = 16
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, Union

from .rules import ConfigError, Rule, build_rule


@dataclass
class Config:
    clock: str
    edge: str = "posedge"
    reset: Optional[str] = None
    reset_active: int = 0
    holdoff: int = 0
    rules: list[Rule] = field(default_factory=list)
    source: str = "<dict>"

    def required_signals(self) -> list[str]:
        names = [self.clock] + ([self.reset] if self.reset else [])
        for rule in self.rules:
            names.extend(rule.uses())
        return list(dict.fromkeys(names))  # dedupe, keep order


def _section(data: dict, key: str, allowed: set[str], required: bool) -> dict:
    sec = data.get(key)
    if sec is None:
        if required:
            raise ConfigError(f"missing [{key}] section")
        return {}
    if not isinstance(sec, dict):
        raise ConfigError(f"[{key}] must be a table")
    extra = sorted(set(sec) - allowed)
    if extra:
        raise ConfigError(f"[{key}]: unknown key(s) {extra}")
    return sec


def config_from_dict(data: dict[str, Any], source: str = "<dict>") -> Config:
    extra = sorted(set(data) - {"clock", "reset", "rules"})
    if extra:
        raise ConfigError(f"unknown top-level key(s) {extra}")

    clock = _section(data, "clock", {"signal", "edge"}, required=True)
    if "signal" not in clock:
        raise ConfigError("[clock] needs 'signal'")
    edge = clock.get("edge", "posedge")
    if edge not in ("posedge", "negedge"):
        raise ConfigError("[clock] edge must be 'posedge' or 'negedge'")

    reset = _section(data, "reset", {"signal", "active", "holdoff"}, required=False)
    if reset and "signal" not in reset:
        raise ConfigError("[reset] needs 'signal'")
    if reset and reset.get("active") not in (0, 1):
        raise ConfigError("[reset] needs 'active' = 0 or 1 (the level that means in-reset)")
    holdoff = reset.get("holdoff", 0)
    if not isinstance(holdoff, int) or holdoff < 0:
        raise ConfigError("[reset] holdoff must be an integer >= 0")

    raw_rules = data.get("rules", [])
    if not isinstance(raw_rules, list) or not raw_rules:
        raise ConfigError("need at least one [[rules]] entry")
    rules = [build_rule(i, r) for i, r in enumerate(raw_rules)]
    seen: set[str] = set()
    for rule in rules:
        if rule.name in seen:
            raise ConfigError(f"duplicate rule name {rule.name!r}")
        seen.add(rule.name)

    return Config(
        clock=clock["signal"],
        edge=edge,
        reset=reset.get("signal"),
        reset_active=reset.get("active", 0),
        holdoff=holdoff,
        rules=rules,
        source=source,
    )


def load_config(path: Union[str, Path]) -> Config:
    try:
        with open(path, "rb") as fh:
            data = tomllib.load(fh)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: {exc}") from None
    return config_from_dict(data, source=str(path))
