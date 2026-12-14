"""Rule plumbing: the Violation record, the per-run Context, and the Rule base
class with a small registry so new checks can be added with one decorator."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, ClassVar, Iterator, Optional

from ..waveform import Signal, Waveform, truthy


class ConfigError(ValueError):
    """Bad rule parameters or a config that does not match the waveform."""


@dataclass(frozen=True)
class Violation:
    rule: str        # the name the user gave this rule instance
    check: str       # e.g. "handshake.valid_dropped"
    category: str    # timing | handshake | stall | x
    cycle: int       # clock edge index, 0 = first edge in the dump
    time: int        # simulation time of that edge, in VCD time units
    message: str
    signals: tuple[str, ...] = ()

    @property
    def key(self) -> str:
        """Identity used by the baseline: which rule, which check, which
        cycle. Two runs of a deterministic sim produce identical keys."""
        return f"{self.rule}:{self.check}@{self.cycle}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule": self.rule,
            "check": self.check,
            "category": self.category,
            "cycle": self.cycle,
            "time": self.time,
            "message": self.message,
            "signals": list(self.signals),
            "key": self.key,
        }


@dataclass
class Context:
    """Everything a rule needs, computed once per run.

    edges[k]  : time of clock edge k
    active[k] : False while reset is asserted (and during holdoff after it)
    sample(n) : the signal sampled just before every edge, cached
    """
    wave: Waveform
    clock: Signal
    edges: list[int]
    active: list[bool]
    _cache: dict[str, list[str]] = field(default_factory=dict)

    def signal(self, name: str) -> Signal:
        return self.wave.find(name)

    def sample(self, name: str) -> list[str]:
        sig = self.wave.find(name)
        if sig.name not in self._cache:
            self._cache[sig.name] = sig.sample(self.edges)
        return self._cache[sig.name]

    def truth(self, name: str) -> list[Optional[bool]]:
        return [truthy(v) for v in self.sample(name)]

    def all_true(self, names: list[str]) -> list[bool]:
        """Cycle-by-cycle AND of several signals. Unknown counts as false."""
        columns = [self.truth(n) for n in names]
        return [all(col[k] is True for col in columns) for k in range(len(self.edges))]


class Rule:
    """Base class. Subclasses declare `type_name`, `category` and the
    parameters they accept, then implement `check`."""

    type_name: ClassVar[str] = ""
    category: ClassVar[str] = ""
    description: ClassVar[str] = ""
    required: ClassVar[dict[str, type]] = {}
    optional: ClassVar[dict[str, tuple[type, Any]]] = {}

    def __init__(self, name: str, params: dict[str, Any]):
        self.name = name
        allowed = set(self.required) | set(self.optional) | {"type", "name"}
        unknown = sorted(set(params) - allowed)
        if unknown:
            raise ConfigError(
                f"rule {name!r} ({self.type_name}): unknown parameter(s) {unknown}; "
                f"allowed: {sorted(allowed - {'type', 'name'})}"
            )
        for key, typ in self.required.items():
            if key not in params:
                raise ConfigError(f"rule {name!r} ({self.type_name}): missing {key!r}")
            setattr(self, key, self._coerce(key, params[key], typ))
        for key, (typ, default) in self.optional.items():
            value = params.get(key, default)
            setattr(self, key, None if value is None else self._coerce(key, value, typ))
        self.validate()

    def _coerce(self, key: str, value: Any, typ: type) -> Any:
        if typ is list:
            if isinstance(value, str):
                return [value]
            if isinstance(value, list) and all(isinstance(v, str) for v in value):
                return value
        elif typ is int:
            if isinstance(value, int) and not isinstance(value, bool):
                return value
        elif isinstance(value, typ):
            return value
        raise ConfigError(
            f"rule {self.name!r} ({self.type_name}): {key!r} must be {typ.__name__}, "
            f"got {value!r}"
        )

    def validate(self) -> None:
        """Hook for cross-parameter checks."""

    def uses(self) -> list[str]:
        raise NotImplementedError

    def check(self, ctx: Context) -> Iterator[Violation]:
        raise NotImplementedError

    def violation(self, ctx: Context, check: str, cycle: int, message: str,
                  signals: tuple[str, ...] = (), category: str = "") -> Violation:
        return Violation(
            rule=self.name,
            check=f"{self.type_name}.{check}",
            category=category or self.category,
            cycle=cycle,
            time=ctx.edges[cycle],
            message=message,
            signals=signals,
        )


REGISTRY: dict[str, type[Rule]] = {}


def register(cls: type[Rule]) -> type[Rule]:
    if not cls.type_name:
        raise TypeError(f"{cls.__name__} has no type_name")
    REGISTRY[cls.type_name] = cls
    return cls


def build_rule(index: int, params: dict[str, Any]) -> Rule:
    if "type" not in params:
        raise ConfigError(f"rule #{index + 1} has no 'type'")
    typ = params["type"]
    if typ not in REGISTRY:
        raise ConfigError(f"rule #{index + 1}: unknown type {typ!r}; known: {sorted(REGISTRY)}")
    name = params.get("name") or f"{typ}_{index + 1}"
    return REGISTRY[typ](name, params)


def positive(rule: Rule, key: str, allow_zero: bool = False) -> None:
    value = getattr(rule, key)
    if value is None:
        return
    if value < 0 or (value == 0 and not allow_zero):
        raise ConfigError(f"rule {rule.name!r}: {key!r} must be {'>= 0' if allow_zero else '> 0'}")


def episodes(flags: list[bool]) -> Iterator[tuple[int, int]]:
    """Yield (start, length) for every run of consecutive True values."""
    start: Optional[int] = None
    for k, flag in enumerate(flags):
        if flag and start is None:
            start = k
        elif not flag and start is not None:
            yield start, k - start
            start = None
    if start is not None:
        yield start, len(flags) - start


Factory = Callable[[str, dict[str, Any]], Rule]
