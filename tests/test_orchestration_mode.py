"""Behavioral tests for ``orchestration_mode``."""

from __future__ import annotations

import os
from unittest.mock import patch

import pytest

from pytest_lanes.constants import TEST_ORCHESTRATION_CHILD_ENV
from pytest_lanes.mode import orchestration_mode


class _FakeConfig:
    def __init__(
        self,
        full: bool = False,
        explain: bool = False,
        invocation_args: tuple[str, ...] = (),
        positional: tuple[str, ...] = (),
        enabled_options: tuple[str, ...] = (),
    ) -> None:
        self._full = full
        self._explain = explain
        self._positional = list(positional)
        self._enabled_options = set(enabled_options)
        self.invocation_params = type("InvocationParams", (), {"args": invocation_args})

    def getoption(self, option_name: str) -> object:
        if option_name == "--lanes-full":
            return self._full
        if option_name == "--lanes-explain":
            return self._explain
        if option_name == "file_or_dir":
            return self._positional
        return option_name in self._enabled_options


def _without_child_env_var():
    return patch.dict(os.environ, {TEST_ORCHESTRATION_CHILD_ENV: ""}, clear=False)


def test_full_flag_with_dot_target_yields_full_mode() -> None:
    config = _FakeConfig(full=True, invocation_args=(".", "--lanes-full"))

    with _without_child_env_var():
        assert orchestration_mode(config) == "full"


def test_dot_target_without_full_flag_yields_standard_mode() -> None:
    config = _FakeConfig(invocation_args=(".",))

    with _without_child_env_var():
        assert orchestration_mode(config) == "standard"


def test_targeted_path_bypasses_orchestration_even_with_full_flag() -> None:
    config = _FakeConfig(
        full=True,
        invocation_args=("test_full_build_verification.py", "--lanes-full"),
        positional=("test_full_build_verification.py",),
    )

    assert orchestration_mode(config) is None


def test_keyword_filter_bypasses_orchestration() -> None:
    config = _FakeConfig(
        full=True, invocation_args=(".", "-k", "checkout", "--lanes-full")
    )

    assert orchestration_mode(config) is None


def test_lane_flag_bypasses_orchestration() -> None:
    config = _FakeConfig(invocation_args=(".", "--lane=postgres"))

    with _without_child_env_var():
        assert orchestration_mode(config) is None


def test_lanes_explain_flag_bypasses_orchestration() -> None:
    config = _FakeConfig(explain=True, invocation_args=(".", "--lanes-explain"))

    with _without_child_env_var():
        assert orchestration_mode(config) is None


def test_child_environment_variable_disables_orchestration() -> None:
    config = _FakeConfig(invocation_args=(".",))

    with patch.dict(os.environ, {TEST_ORCHESTRATION_CHILD_ENV: "1"}, clear=False):
        assert orchestration_mode(config) is None


@pytest.mark.parametrize(
    "parsed_option",
    [
        "lf",
        "failedfirst",
        "newfirst",
        "stepwise",
        "stepwise_skip",
        "stepwise_reset",
        "cacheclear",
        "cacheshow",
    ],
)
def test_options_that_need_the_cache_step_aside_wherever_they_were_set(
    parsed_option: str,
) -> None:
    # Lanes run with the cache plugin off, so these would crash every lane.
    config = _FakeConfig(invocation_args=(".",), enabled_options=(parsed_option,))

    with _without_child_env_var():
        assert orchestration_mode(config) is None


@pytest.mark.parametrize(
    "parsed_option",
    [
        "collectonly",
        "setupplan",
        "setuponly",
        "usepdb",
        "trace",
    ],
)
def test_inspection_and_debugging_options_step_aside(parsed_option: str) -> None:
    config = _FakeConfig(invocation_args=(".",), enabled_options=(parsed_option,))

    with _without_child_env_var():
        assert orchestration_mode(config) is None


def test_a_lane_chosen_through_addopts_steps_aside() -> None:
    config = _FakeConfig(invocation_args=(".",), enabled_options=("--lane",))

    with _without_child_env_var():
        assert orchestration_mode(config) is None


def test_the_rootdir_written_with_a_trailing_slash_is_not_a_targeted_path() -> None:
    config = _FakeConfig(invocation_args=("./",), positional=("./",))

    with _without_child_env_var():
        assert orchestration_mode(config) == "standard"
