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


def _typed_positional_args(config: LaneModeConfig) -> tuple[str, ...]:
    """Positional args the user typed; ini addopts and PYTEST_ADDOPTS paths don't count."""
    positional = config.getoption("file_or_dir")
    if not isinstance(positional, (list, tuple)):
        return ()
    typed = set(invocation_args(config))
    return tuple(arg for arg in positional if arg in typed)


def orchestration_mode(config: LaneModeConfig) -> str | None:
    if is_lane_child():
        return None

    if has_custom_selection(invocation_args(config)):
        return None
    # Read pytest's parse, not raw argv: in "--tb short" the word "short" is no path.
    if has_targeted_paths(_typed_positional_args(config)):
        return None

    if _option_enabled(config, "--lanes-explain"):
        return None

    if _option_enabled(config, "--lanes-full"):
        return "full"
    return "standard"
