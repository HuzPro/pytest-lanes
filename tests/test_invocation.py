"""Behavioral tests for argv inspection around the zero-config flags."""

from __future__ import annotations

import os

import pytest

from pytest_lanes.invocation import (
    has_custom_selection,
    has_targeted_paths,
    passthrough_args_for_lanes,
)


def test_only_a_named_path_beyond_the_rootdir_is_a_targeted_run() -> None:
    assert has_targeted_paths(()) is False
    assert has_targeted_paths((".",)) is False
    assert has_targeted_paths(("tests/db",)) is True
    assert has_targeted_paths((".", "tests/test_api.py::test_login")) is True


@pytest.mark.parametrize(
    "argument",
    [
        "-k",
        "-m",
        "-kcheckout",
        "-mslow",
        "-vk",
        "-xvm",
        "-vktest_io",
        "-vmunit_1",
        "--lane",
        "--lane=db",
        "--lf",
        "--ff",
        "--last-failed",
        "--failed-first",
    ],
)
def test_selection_arguments_are_a_custom_selection(argument: str) -> None:
    assert has_custom_selection((".", argument)) is True


@pytest.mark.parametrize(
    "argument",
    [
        "--lanes-full",
        "--lanes-auto",
        "--lanes-suggest",
        "--lanes-no-shard",
        "--lane-def",
        "--lane-def=db=tests/db",
    ],
)
def test_lanes_own_flags_are_not_a_custom_selection(argument: str) -> None:
    assert has_custom_selection((".", argument)) is False


def test_passthrough_strips_lane_def_pairs_and_inline_forms() -> None:
    args = (".", "--lane-def", "db=tests/db", "--lane-def=api=tests/api", "-q")

    assert passthrough_args_for_lanes(args) == ("-q",)


def test_passthrough_strips_the_lanes_auto_flag() -> None:
    assert passthrough_args_for_lanes((".", "--lanes-auto", "-q")) == ("-q",)


@pytest.mark.parametrize("argument", ["-vs", "-rs", "-rk", "-pno:cacheprovider"])
def test_a_short_cluster_without_a_selection_flag_is_not_a_custom_selection(
    argument: str,
) -> None:
    # In -rk the k is -r's value; in -pno:... the m-free cluster is a plugin name.
    assert has_custom_selection((".", argument)) is False


@pytest.mark.parametrize("rootdir", sorted({".", "./", f".{os.sep}"}))
def test_passthrough_drops_every_spelling_of_the_rootdir(rootdir: str) -> None:
    # Passed on, the rootdir would make every lane collect the whole suite.
    assert passthrough_args_for_lanes((rootdir, "-q")) == ("-q",)


def test_passthrough_keeps_an_empty_option_value() -> None:
    args = ("--cov=.", "--cov-report", "")

    assert passthrough_args_for_lanes(args) == args
