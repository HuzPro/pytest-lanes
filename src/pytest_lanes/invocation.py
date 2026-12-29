"""Invocation parsing helpers for pytest orchestration decisions."""

from __future__ import annotations

import os
import shlex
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
_SELECTING_SHORT_OPTIONS = frozenset("km")
# Short options whose value is the rest of the cluster, as in -rs or -pno:warnings.
_VALUE_TAKING_SHORT_OPTIONS = frozenset("cnoprW")
_OPTIONAL_VALUE_LONG_OPTIONS = frozenset({"--cov"})
_VALUE_TAKING_LONG_OPTIONS = frozenset(
    {
        "--assert",
        "--basetemp",
        "--capture",
        "--code-highlight",
        "--color",
        "--confcutdir",
        "--config-file",
        "--cov",
        "--cov-config",
        "--cov-context",
        "--cov-fail-under",
        "--cov-precision",
        "--cov-report",
        "--deselect",
        "--dist",
        "--doctest-glob",
        "--doctest-report",
        "--durations",
        "--durations-min",
        "--ignore",
        "--ignore-glob",
        "--import-mode",
        "--junit-prefix",
        "--junit-xml",
        "--junitprefix",
        "--junitxml",
        "--lane",
        "--lanes-max-workers",
        "--last-failed-no-failures",
        "--lfnf",
        "--log-cli-date-format",
        "--log-cli-format",
        "--log-cli-level",
        "--log-date-format",
        "--log-file",
        "--log-file-date-format",
        "--log-file-format",
        "--log-file-level",
        "--log-format",
        "--log-level",
        "--maxfail",
        "--maxprocesses",
        "--numprocesses",
        "--override-ini",
        "--pastebin",
        "--pdbcls",
        "--pythonwarnings",
        "--rootdir",
        "--rsyncdir",
        "--rsyncignore",
        "--show-capture",
        "--tb",
        "--tx",
    }
)


def invocation_args(config: SupportsInvocationParams) -> tuple[str, ...]:
    return tuple(str(arg) for arg in config.invocation_params.args)


def effective_invocation_args(config: SupportsInvocationParams) -> tuple[str, ...]:
    """Combine ini addopts, PYTEST_ADDOPTS, and CLI args in pytest's precedence order."""
    ini_addopts = _ini_addopts(config)
    env_addopts = _env_addopts()
    return (*ini_addopts, *env_addopts, *invocation_args(config))


def _ini_addopts(config: SupportsInvocationParams) -> tuple[str, ...]:
    getini = getattr(config, "getini", None)
    if not callable(getini):
        return ()
    try:
        raw = getini("addopts")
    except (KeyError, ValueError):
        return ()
    if isinstance(raw, str):
        return _safe_shlex_split(raw)
    if isinstance(raw, Sequence):
        return tuple(str(token) for token in raw)
    return ()


def _env_addopts() -> tuple[str, ...]:
    raw = os.environ.get("PYTEST_ADDOPTS", "")
    return _safe_shlex_split(raw) if raw else ()


def _safe_shlex_split(text: str) -> tuple[str, ...]:
    try:
        return tuple(shlex.split(text))
    except ValueError:
        return ()


def has_custom_selection(invocation_args_value: tuple[str, ...]) -> bool:
    return any(
        arg in SELECTION_FLAGS
        or arg.startswith(_SELECTION_PREFIXES)
        or _cluster_selects(arg)
        for arg in invocation_args_value
    )


def _cluster_selects(arg: str) -> bool:
    """Whether a cluster like -vk or -vktest_io carries -k or -m before any value."""
    if arg.startswith("--") or not arg.startswith("-"):
        return False
    for flag in arg[1:]:
        if flag in _SELECTING_SHORT_OPTIONS:
            return True
        if flag in _VALUE_TAKING_SHORT_OPTIONS or not flag.isalpha():
            return False
    return False


def _is_rootdir(arg: str) -> bool:
    # normpath("") is "." too, and an empty option value is no path.
    return bool(arg) and os.path.normpath(arg) == "."


def has_targeted_paths(positional_args: Sequence[str]) -> bool:
    """Whether pytest's parsed positional arguments name anything but the rootdir."""
    return any(not _is_rootdir(arg) for arg in positional_args)


def passthrough_args_for_lanes(
    invocation_args_value: tuple[str, ...],
) -> tuple[str, ...]:
    passthrough: list[str] = []
    expect_value = False
    value_optional = False
    after_double_dash = False
    for arg in _args_without_lane_def_values(invocation_args_value):
        if expect_value and not (value_optional and arg.startswith("-")):
            passthrough.append(arg)
            expect_value = False
            value_optional = False
            continue
        expect_value = False
        value_optional = False

        if arg == "--":
            after_double_dash = True
            passthrough.append(arg)
            continue

        # A rootdir passed through would make every lane collect the whole suite.
        if _is_rootdir(arg):
            continue
        if arg.startswith("--lane-def=") or arg == "--lanes-auto":
            continue

        passthrough.append(arg)
        if not after_double_dash and _takes_next_token_value(arg):
            expect_value = True
            value_optional = arg in _OPTIONAL_VALUE_LONG_OPTIONS
    return tuple(passthrough)


def _takes_next_token_value(arg: str) -> bool:
    if arg in _VALUE_TAKING_LONG_OPTIONS:
        return True
    if arg.startswith("-") and not arg.startswith("--") and len(arg) >= 2:
        for index, flag in enumerate(arg[1:], start=1):
            if flag in _VALUE_TAKING_SHORT_OPTIONS or flag in _SELECTING_SHORT_OPTIONS:
                return index == len(arg) - 1
    return False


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
