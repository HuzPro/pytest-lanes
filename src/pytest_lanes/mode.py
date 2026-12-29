"""Mode selection for lane orchestration."""

from __future__ import annotations

from typing import Protocol

from pytest_lanes.constants import is_lane_child
from pytest_lanes.invocation import (
    SupportsInvocationParams,
    has_custom_selection,
    has_targeted_paths,
    invocation_args,
)


class LaneModeConfig(SupportsInvocationParams, Protocol):
    """The part of a pytest config that mode selection reads."""

    def getoption(self, name: str) -> object: ...


def _option_enabled(config: LaneModeConfig, option_name: str) -> bool:
    try:
        return bool(config.getoption(option_name))
    except (TypeError, ValueError):
        # pytest raises for an option no plugin registered.
        return False


def _positional_args(config: LaneModeConfig) -> tuple[str, ...]:
    positional = config.getoption("file_or_dir")
    return tuple(positional) if isinstance(positional, (list, tuple)) else ()


# Lane children run without the cache plugin, so these options would crash every lane.
# Read from pytest's parse so ini addopts and PYTEST_ADDOPTS count too.
_CACHE_DEPENDENT_OPTIONS = (
    "lf",
    "failedfirst",
    "newfirst",
    "cacheclear",
    "cacheshow",
    "stepwise",
    "stepwise_skip",
    "stepwise_reset",
)

# Inspection and interactive debugging flags need a single foreground pytest process.
_PASSTHROUGH_BYPASS_OPTIONS = (
    "collectonly",
    "setupplan",
    "setuponly",
    "usepdb",
    "trace",
)


def orchestration_mode(config: LaneModeConfig) -> str | None:
    if is_lane_child():
        return None

    if has_custom_selection(invocation_args(config)):
        return None
    if any(
        _option_enabled(config, name)
        for name in (
            *_CACHE_DEPENDENT_OPTIONS,
            *_PASSTHROUGH_BYPASS_OPTIONS,
            "--lane",
        )
    ):
        return None
    # Read pytest's parse, not raw argv: in "--tb short" the word "short" is no path.
    if has_targeted_paths(_positional_args(config)):
        return None

    if _option_enabled(config, "--lanes-explain"):
        return None

    if _option_enabled(config, "--lanes-full"):
        return "full"
    return "standard"
