"""Behavioral tests for per-lane report staging."""

from __future__ import annotations

from pathlib import Path

from pytest_lanes.lanes import LaneCommand
from pytest_lanes.report_aggregation import prepare_lane_reports


def _commands(*args: str) -> list[LaneCommand]:
    return [
        LaneCommand(name="io", args=tuple(args)),
        LaneCommand(name="other", args=tuple(args)),
    ]


def test_lanes_without_report_arguments_are_left_untouched(tmp_path: Path) -> None:
    # Arrange
    commands = _commands("-q", "io_tests")

    # Act
    prepared, plan = prepare_lane_reports(commands, staging_dir=tmp_path)

    # Assert: nothing to aggregate, nothing to rewrite.
    assert [command.args for command in prepared] == [
        command.args for command in commands
    ]
    assert plan.junit_target is None
    assert plan.coverage_requested is False


def test_each_lane_writes_its_junit_report_to_its_own_staging_path(
    tmp_path: Path,
) -> None:
    # Arrange
    commands = _commands("-q", "--junitxml=report.xml")

    # Act
    prepared, plan = prepare_lane_reports(commands, staging_dir=tmp_path)

    # Assert: the user's path is remembered once, and no two lanes share a path.
    assert plan.junit_target == "report.xml"
    written = [
        argument
        for command in prepared
        for argument in command.args
        if argument.startswith("--junitxml=")
    ]
    assert len(written) == len(commands)
    assert len(set(written)) == len(commands)
    assert all("report.xml" not in argument for argument in written)


def test_each_lane_measures_coverage_into_its_own_data_file(tmp_path: Path) -> None:
    # Arrange
    commands = _commands("-q", "--cov=pkg")

    # Act
    prepared, plan = prepare_lane_reports(commands, staging_dir=tmp_path)

    # Assert: measurement survives, into per-lane data files.
    assert plan.coverage_requested is True
    assert all("--cov=pkg" in command.args for command in prepared)
    data_files = [dict(command.env_set)["COVERAGE_FILE"] for command in prepared]
    assert len(set(data_files)) == len(commands)


def test_child_lanes_do_not_emit_their_own_partial_coverage_reports(
    tmp_path: Path,
) -> None:
    # Arrange
    commands = _commands("-q", "--cov=pkg", "--cov-report=xml:cov.xml")

    # Act
    prepared, plan = prepare_lane_reports(commands, staging_dir=tmp_path)

    # Assert: request remembered for the parent; children silenced.
    assert plan.coverage_reports == ("xml:cov.xml",)
    for command in prepared:
        assert "--cov-report=xml:cov.xml" not in command.args
        assert "--cov-report=" in command.args


def test_explicitly_disabled_coverage_report_is_not_resurrected(
    tmp_path: Path,
) -> None:
    # Arrange: `--cov-report=` means "measure, report nothing".
    commands = _commands("-q", "--cov=pkg", "--cov-report=")

    # Act
    _, plan = prepare_lane_reports(commands, staging_dir=tmp_path)

    # Assert
    assert plan.coverage_requested is True
    assert plan.coverage_reports == ()


def test_combined_coverage_reports_skip_unreadable_sources_like_pytest_cov(
    tmp_path: Path, monkeypatch
) -> None:
    # pytest-cov passes ignore_errors=True; a stray exec'd "file" must not sink the report.
    from pytest_lanes import report_aggregation

    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        report_aggregation,
        "_run_coverage",
        lambda arguments: calls.append(arguments) or True,
    )
    plan = report_aggregation.LaneReportPlan(
        staging_dir=tmp_path,
        coverage_requested=True,
        coverage_reports=("term-missing", "xml:cov.xml", "html:htmlcov"),
    )

    report_aggregation.aggregate_lane_reports(plan, ["db", "other"])

    combine, *reports = calls
    assert combine[0] == "combine"
    assert len(reports) == 3
    assert all("--ignore-errors" in report for report in reports)


def test_bare_cov_flag_defaults_to_terminal_report(tmp_path: Path) -> None:
    commands = _commands("-q", "--cov=pkg")

    _, plan = prepare_lane_reports(commands, staging_dir=tmp_path)

    assert plan.coverage_requested is True
    assert plan.coverage_reports == ("term",)


def test_effective_args_from_addopts_stage_junit_and_coverage(tmp_path: Path) -> None:
    commands = _commands("-q", "io_tests")

    prepared, plan = prepare_lane_reports(
        commands,
        staging_dir=tmp_path,
        effective_args=("--cov=pkg", "--junitxml=out.xml"),
    )

    assert plan.junit_target == "out.xml"
    assert plan.coverage_requested is True
    assert plan.coverage_reports == ("term",)
    for command in prepared:
        assert any(arg.startswith("--junitxml=") for arg in command.args)
        assert "--cov-report=" in command.args
        assert "COVERAGE_FILE" in dict(command.env_set)


def test_cov_fail_under_is_stripped_from_children_and_enforced_in_parent(
    tmp_path: Path, monkeypatch
) -> None:
    from pytest_lanes import report_aggregation

    commands = _commands(
        "-q",
        "--cov=pkg",
        "--cov-config=custom.ini",
        "--cov-append",
        "--cov-fail-under=85",
    )

    prepared, plan = prepare_lane_reports(commands, staging_dir=tmp_path)

    assert plan.coverage_config == "custom.ini"
    assert plan.coverage_append is True
    assert plan.coverage_fail_under == "85"
    for command in prepared:
        assert all("--cov-fail-under" not in arg for arg in command.args)
        assert "--cov-config=custom.ini" in command.args

    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        report_aggregation,
        "_run_coverage",
        lambda arguments: calls.append(arguments) or (arguments[0] == "combine"),
    )

    exit_code = report_aggregation.aggregate_lane_reports(plan, ["io", "other"])

    assert exit_code != 0
    combine, report = calls
    assert combine == ("combine", "--append", "--rcfile=custom.ini", str(tmp_path))
    assert report == (
        "report",
        "--ignore-errors",
        "--rcfile=custom.ini",
        "--fail-under=85",
    )


def test_cov_fail_under_still_enforced_when_reports_are_suppressed(
    tmp_path: Path, monkeypatch
) -> None:
    from pytest_lanes import report_aggregation

    commands = _commands("--cov=pkg", "--cov-report=", "--cov-fail-under=90")
    _, plan = prepare_lane_reports(commands, staging_dir=tmp_path)

    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        report_aggregation,
        "_run_coverage",
        lambda arguments: calls.append(arguments) or True,
    )

    exit_code = report_aggregation.aggregate_lane_reports(plan, ["io", "other"])

    assert exit_code == 0
    assert calls == [
        ("combine", str(tmp_path)),
        ("report", "--ignore-errors", "--fail-under=90"),
    ]
