"""wavecheck: post-simulation protocol and timing checker for VCD waveforms."""

__version__ = "0.1.0"

from .config import Config, config_from_dict, load_config  # noqa: E402
from .engine import Result, check_file, run_checks  # noqa: E402
from .vcd import parse_vcd  # noqa: E402

__all__ = ["Config", "Result", "check_file", "config_from_dict", "load_config",
           "parse_vcd", "run_checks", "__version__"]
