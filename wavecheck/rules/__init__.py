"""Importing this package registers every built-in rule type."""

from .base import REGISTRY, ConfigError, Context, Rule, Violation, build_rule, register
from . import handshake, stall, timing  # noqa: F401  (registration side effects)

__all__ = ["REGISTRY", "ConfigError", "Context", "Rule", "Violation", "build_rule", "register"]
