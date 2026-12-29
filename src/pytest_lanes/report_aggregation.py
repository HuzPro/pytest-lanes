"""Give every lane its own report files, then aggregate them for the user."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from pytest import ExitCode

from pytest_lanes.constants import ENV_ENABLED, STAGE_COVERAGE_ENV
from pytest_lanes.coverage_support import (
    args_without_coverage_fail_under,
    args_without_coverage_reports,
    coverage_config_path,
    coverage_fail_under,
    coverage_report_command,
    is_coverage_append_requested,
    is_coverage_requested,
    lane_coverage_env,
    requested_coverage_reports,
)
from pytest_lanes.lanes import LaneCommand
from pytest_lanes.report_merge import (
    JunitMergeError,
    args_with_lane_junit_path,
    junit_target_path,
    lane_junit_path,
    merged_junit_document,
)

# pytest-cov reads an empty report spec as "measure, report nothing"; honour it.
_NO_REPORT_SPEC = ""
_DEFAULT_COVERAGE_REPORTS = ("term",)
_SUPPRESS_CHILD_REPORTS = "--cov-report="
_COVERAGE_MODULE = "coverage"
_COMBINE_COMMAND = "combine"
# pytest-cov reports with ignore_errors=True; a code object with no source file must not sink the report.
_IGNORE_ERRORS_FLAG = "--ignore-errors"
_FAIL_UNDER_SUPPORTED_COMMANDS = frozenset({"report", "xml", "json", "lcov", "html"})


@dataclass(frozen=True)
class LaneReportPlan:
    """What the parent owes the user once the lanes have finished."""

    staging_dir: Path
    junit_target: str | None = None
    coverage_requested: bool = False
    coverage_reports: tuple[str, ...] = ()
    coverage_config: str | None = None
    coverage_append: bool = False
    coverage_fail_under: str | None = None

    @property
    def has_work(self) -> bool:
        return self.junit_target is not None or self.coverage_requested


def prepare_lane_reports(
    commands: Sequence[LaneCommand],
    staging_dir: Path,
    effective_args: tuple[str, ...] | None = None,
) -> tuple[list[LaneCommand], LaneReportPlan]:
    """Redirect each lane's report output into ``staging_dir``."""
    requested_args = (
        effective_args
        if effective_args is not None
        else (commands[0].args if commands else ())
    )
    coverage_requested = is_coverage_requested(requested_args)
    raw_reports = requested_coverage_reports(requested_args)
    if not coverage_requested:
        coverage_reports: tuple[str, ...] = ()
    elif not raw_reports:
        coverage_reports = _DEFAULT_COVERAGE_REPORTS
    else:
        coverage_reports = tuple(
            report for report in raw_reports if report != _NO_REPORT_SPEC
        )

    plan = LaneReportPlan(
        staging_dir=staging_dir,
        junit_target=junit_target_path(requested_args),
        coverage_requested=coverage_requested,
        coverage_reports=coverage_reports,
        coverage_config=(
            coverage_config_path(requested_args) if coverage_requested else None
        ),
        coverage_append=(
            is_coverage_append_requested(requested_args)
            if coverage_requested
            else False
        ),
        coverage_fail_under=(
            coverage_fail_under(requested_args) if coverage_requested else None
        ),
    )
    if not plan.has_work:
        return list(commands), plan
    return [_prepared(command, plan) for command in commands], plan


def _prepared(command: LaneCommand, plan: LaneReportPlan) -> LaneCommand:
    args = command.args
    env_set = command.env_set
    if plan.junit_target is not None:
        args = args_with_lane_junit_path(
            args, command.name, plan.staging_dir, append_if_missing=True
        )
    if plan.coverage_requested:
        stripped = args_without_coverage_fail_under(args_without_coverage_reports(args))
        args = (*stripped, _SUPPRESS_CHILD_REPORTS)
        env_set = (
            *env_set,
            *lane_coverage_env(command.name, plan.staging_dir),
            (STAGE_COVERAGE_ENV, ENV_ENABLED),
        )
    return replace(command, args=args, env_set=env_set)


def aggregate_lane_reports(plan: LaneReportPlan, lane_names: Iterable[str]) -> int:
    """Fold the staged per-lane reports into the artifacts the user asked for."""
    if plan.junit_target is not None:
        _merge_junit_reports(plan, lane_names)
    if plan.coverage_requested:
        return _combine_coverage(plan)
    return 0


def _merge_junit_reports(plan: LaneReportPlan, lane_names: Iterable[str]) -> None:
    if not plan.junit_target:
        return
    documents = [
        path.read_text(encoding="utf-8")
        for path in (lane_junit_path(name, plan.staging_dir) for name in lane_names)
        if path.exists()
    ]
    if not documents:
        return
    try:
        merged = merged_junit_document(documents)
    except JunitMergeError as error:
        print(f"pytest-lanes: could not merge lane JUnit reports: {error}")
        return
    target = Path(plan.junit_target)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(merged, encoding="utf-8")


def _staged_coverage_targets(staging_dir: Path) -> tuple[str, ...]:
    if not staging_dir.exists():
        return (str(staging_dir),)
    files = tuple(
        str(path)
        for path in sorted(staging_dir.iterdir())
        if path.is_file() and path.name.startswith(".coverage.")
    )
    return files or (str(staging_dir),)


def _combine_coverage(plan: LaneReportPlan) -> int:
    rcfile_args = (f"--rcfile={plan.coverage_config}",) if plan.coverage_config else ()
    append_args = ("--append",) if plan.coverage_append else ()
    targets = _staged_coverage_targets(plan.staging_dir)
    if not _run_coverage((_COMBINE_COMMAND, *append_args, *rcfile_args, *targets)):
        return int(ExitCode.TESTS_FAILED)

    exit_code = 0
    fail_under_checked = False
    for report in plan.coverage_reports:
        command = coverage_report_command(report)
        if command is None:
            # An unsupported spec is reported, never silently dropped.
            print(
                f"pytest-lanes: coverage report '{report}' is not supported "
                "for lane runs; the combined data file was still written."
            )
            continue
        report_args = (*command, _IGNORE_ERRORS_FLAG, *rcfile_args)
        if (
            plan.coverage_fail_under is not None
            and not fail_under_checked
            and command[0] in _FAIL_UNDER_SUPPORTED_COMMANDS
        ):
            report_args = (*report_args, f"--fail-under={plan.coverage_fail_under}")
            fail_under_checked = True
        if not _run_coverage(report_args):
            exit_code = int(ExitCode.TESTS_FAILED)

    if plan.coverage_fail_under is not None and not fail_under_checked:
        check_args = (
            "report",
            _IGNORE_ERRORS_FLAG,
            *rcfile_args,
            f"--fail-under={plan.coverage_fail_under}",
        )
        if not _run_coverage(check_args):
            exit_code = int(ExitCode.TESTS_FAILED)

    return exit_code


def _run_coverage(arguments: tuple[str, ...]) -> bool:
    completed = subprocess.run(
        [sys.executable, "-m", _COVERAGE_MODULE, *arguments],
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        if completed.stdout:
            print(completed.stdout.rstrip())
        if completed.stderr:
            print(completed.stderr.rstrip())
        print(
            f"pytest-lanes: coverage {arguments[0]} failed "
            f"(exit {completed.returncode})."
        )
        return False
    if completed.stdout:
        print(completed.stdout.rstrip())
    return True
