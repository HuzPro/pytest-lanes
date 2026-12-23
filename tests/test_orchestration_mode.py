"""Behavioral tests for ``orchestration_mode``."""

from __future__ import annotations

import os
from unittest.mock import patch

from pytest_lanes.constants import TEST_ORCHESTRATION_CHILD_ENV
from pytest_lanes.mode import orchestration_mode


class _FakeConfig:
    def __init__(
        self,
        full: bool = False,
        explain: bool = False,
        invocation_args: tuple[str, ...] = (),
        positional: tuple[str, ...] = (),
    ) -> None:
        self._full = full
        self._explain = explain
        self._positional = list(positional)
        self.invocation_params = type("InvocationParams", (), {"args": invocation_args})

    def getoption(self, option_name: str) -> object:
        if option_name == "--lanes-full":
            return self._full
        if option_name == "--lanes-explain":
            return self._explain
        if option_name == "file_or_dir":
            return self._positional
        return False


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


def test_option_value_words_are_not_mistaken_for_a_targeted_path() -> None:
    # pytest parsed "short" as --tb's value, so it is not among the positionals.
    config = _FakeConfig(invocation_args=("--tb", "short"), positional=())

    with _without_child_env_var():
        assert orchestration_mode(config) == "standard"


def test_a_path_supplied_by_ini_addopts_does_not_count_as_a_targeted_run() -> None:
    # addopts = tests puts "tests" in the parse but the user typed nothing.
    config = _FakeConfig(invocation_args=(), positional=("tests",))

    with _without_child_env_var():
        assert orchestration_mode(config) == "standard"
