"""Invocation parsing helpers for pytest orchestration decisions."""

from __future__ import annotations

import os
import re
from collections.abc import Sequence
from typing import Protocol


class SupportsInvocationParams(Protocol):
    """The part of a pytest config that reports the argv it was invoked with."""

    @property
    def invocation_params(self) -> _InvocationParams: ...


class _InvocationParams(Protocol):
    @property
    def args(self) -> Sequence[str]: ...


SELECTION_FLAGS = frozenset(
    {
        "--lane",
        "--lf",
        "--ff",
        "--last-failed",
        "--failed-first",
    }
)

_SELECTION_PREFIXES = ("-k", "-m", "--lane=")
_SHORT_OPTION_CLUSTER = re.compile(r"-[A-Za-z]{2,}")
_SELECTING_SHORT_OPTIONS = frozenset("km")
# Short options whose value is the rest of the cluster, as in -rs or -pno:warnings.
_VALUE_TAKING_SHORT_OPTIONS = frozenset("cnoprW")


def invocation_args(config: SupportsInvocationParams) -> tuple[str, ...]:
    return tuple(str(arg) for arg in config.invocation_params.args)


def has_custom_selection(invocation_args_value: tuple[str, ...]) -> bool:
    return any(
        arg in SELECTION_FLAGS
        or arg.startswith(_SELECTION_PREFIXES)
        or _cluster_selects(arg)
        for arg in invocation_args_value
    )


def _cluster_selects(arg: str) -> bool:
    """Whether a cluster like -vk carries -k or -m before any value starts."""
    if not _SHORT_OPTION_CLUSTER.fullmatch(arg):
        return False
    for flag in arg[1:]:
        if flag in _SELECTING_SHORT_OPTIONS:
            return True
        if flag in _VALUE_TAKING_SHORT_OPTIONS:
            return False
    return False


def has_targeted_paths(positional_args: Sequence[str]) -> bool:
    """Whether pytest's parsed positional arguments name anything but the rootdir."""
    return any(os.path.normpath(arg) != "." for arg in positional_args)


def passthrough_args_for_lanes(
    invocation_args_value: tuple[str, ...],
) -> tuple[str, ...]:
    passthrough: list[str] = []
    for arg in _args_without_lane_def_values(invocation_args_value):
        if arg == ".":
            continue
        if arg.startswith("--lane-def=") or arg == "--lanes-auto":
            continue
        passthrough.append(arg)
    return tuple(passthrough)


def _args_without_lane_def_values(
    invocation_args_value: tuple[str, ...],
) -> tuple[str, ...]:
    """Drop the value token following each bare ``--lane-def`` flag."""
    remaining: list[str] = []
    skip_next = False
    for arg in invocation_args_value:
        if skip_next:
            skip_next = False
            continue
        if arg == "--lane-def":
            skip_next = True
            continue
        remaining.append(arg)
    return tuple(remaining)
