"""Parallel lane subprocess executor for orchestrated pytest runs."""

from __future__ import annotations

import contextlib
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, replace
from pathlib import Path

from pytest import ExitCode

from pytest_lanes.constants import (
    CHILD_DURATIONS_OUT_ENV,
    ENV_ENABLED,
    LANE_POLL_INTERVAL_SECONDS,
    SHOW_LANE_OUTPUT_ENV,
    TEST_ORCHESTRATION_CHILD_ENV,
    env_flag_enabled,
    lane_filename_token,
)
from pytest_lanes.durations import (
    DurationStore,
    InMemoryDurationStore,
    LaneRecord,
    lane_record_from_file,
)
from pytest_lanes.lanes import LaneCommand
from pytest_lanes.report_aggregation import (
    aggregate_lane_reports,
    prepare_lane_reports,
)
from pytest_lanes.reporter import (
    LanePresenterDisplay,
    LaneProgressReporter,
    build_lane_display,
)
from pytest_lanes.scheduler import LaneWorkQueue, ordering_policy_for

UNFINISHED_LANE_EXIT_CODE = int(ExitCode.INTERNAL_ERROR)
_LANE_STOP_GRACE_SECONDS = 5.0
_LANE_REAP_SECONDS = 1.0


@dataclass
class _LaneRun:
    name: str
    process: subprocess.Popen[str]
    exit_code: int | None = None
    tolerate_no_tests: bool = False


@dataclass
class _RunContext:
    lane_output_queue: queue.Queue[tuple[str, str]]
    reporter: LaneProgressReporter
    presenter: LanePresenterDisplay
    durations_dir: Path


def run_lane_commands(
    commands: list[LaneCommand],
    max_workers: int,
    duration_store: DurationStore | None = None,
    shard_parents: Mapping[str, str] | None = None,
    reproduce_overrides: Mapping[str, tuple[str, ...]] | None = None,
    show_lane_output: bool = False,
    report_args: tuple[str, ...] | None = None,
) -> int:
    start_wall = time.perf_counter()
    show_lane_output = show_lane_output or env_flag_enabled(SHOW_LANE_OUTPUT_ENV)
    reports_dir = Path(tempfile.mkdtemp(prefix="pytest-lanes-reports-"))
    durations_dir = Path(tempfile.mkdtemp(prefix="pytest-lanes-durations-"))
    runs: list[_LaneRun] = []
    report_exit_code = 0
    try:
        report_exit_code = _run_lanes(
            commands,
            runs,
            max_workers=max_workers,
            store=duration_store
            if duration_store is not None
            else InMemoryDurationStore(),
            reports_dir=reports_dir,
            durations_dir=durations_dir,
            shard_parents=shard_parents,
            reproduce_overrides=reproduce_overrides,
            show_lane_output=show_lane_output,
            report_args=report_args,
            start_wall=start_wall,
        )
    finally:
        # Deleting a large coverage/html staging tree must not delay the summary.
        shutil.rmtree(reports_dir, ignore_errors=True)
        shutil.rmtree(durations_dir, ignore_errors=True)

    return max(
        _run_exit_code(runs, expected_lane_count=len(commands)),
        report_exit_code,
    )


def _run_lanes(
    commands: list[LaneCommand],
    runs: list[_LaneRun],
    *,
    max_workers: int,
    store: DurationStore,
    reports_dir: Path,
    durations_dir: Path,
    shard_parents: Mapping[str, str] | None,
    reproduce_overrides: Mapping[str, tuple[str, ...]] | None,
    show_lane_output: bool,
    report_args: tuple[str, ...] | None,
    start_wall: float,
) -> int:
    commands, report_plan = prepare_lane_reports(
        commands, staging_dir=reports_dir, effective_args=report_args
    )
    recorded_durations = store.recorded_durations()
    reporter = LaneProgressReporter(expected_durations=recorded_durations)
    reporter.register_lanes(
        [command.name for command in commands],
        reproduce_overrides=reproduce_overrides,
    )
    context = _RunContext(
        lane_output_queue=queue.Queue(),
        reporter=reporter,
        presenter=build_lane_display(reporter, show_lane_stream=show_lane_output),
        durations_dir=durations_dir,
    )
    work_queue = LaneWorkQueue(
        commands,
        max_workers=max_workers,
        policy=ordering_policy_for(recorded_durations),
    )

    readers: list[threading.Thread] = []
    context.presenter.start()
    try:
        _run_scheduling_loop(work_queue, context, runs, readers)
    finally:
        try:
            _stop_running_lanes(runs)
            for reader in readers:
                reader.join(timeout=0.2)
            # Lines a reader queued after the loop's last drain would otherwise be lost.
            drain_lane_output_queue(
                context.lane_output_queue, context.reporter, context.presenter
            )
        finally:
            context.presenter.stop()

    unreported_lanes = _mark_unreported_lanes(reporter, runs, commands)
    _print_lane_outputs(reporter, show_lane_output)

    report_exit_code = aggregate_lane_reports(
        report_plan, [command.name for command in commands]
    )

    wall_seconds = time.perf_counter() - start_wall
    context.presenter.print_summary(wall_seconds=wall_seconds)

    _record_run_durations(
        reporter,
        store,
        durations_dir,
        shard_parents=shard_parents,
        unreported_lanes=unreported_lanes,
    )
    return report_exit_code


def _run_exit_code(runs: Sequence[_LaneRun], expected_lane_count: int) -> int:
    """The worst lane outcome; a lane that never reported one has not passed."""
    codes = [
        # None never reported; negative is a POSIX death by signal (OOM kill, segfault).
        UNFINISHED_LANE_EXIT_CODE
        if run.exit_code is None or run.exit_code < 0
        else run.exit_code
        for run in runs
    ]
    if len(codes) < expected_lane_count:
        codes.append(UNFINISHED_LANE_EXIT_CODE)
    return max(codes, default=0)


def _stop_running_lanes(runs: Sequence[_LaneRun]) -> None:
    """On an interrupted run, don't leave lane processes running on their own."""
    running = [run for run in runs if run.process.poll() is None]
    for run in running:
        with contextlib.suppress(OSError):
            run.process.terminate()
    deadline = time.monotonic() + _LANE_STOP_GRACE_SECONDS
    for run in running:
        try:
            run.process.wait(timeout=max(deadline - time.monotonic(), 0.0))
        except subprocess.TimeoutExpired:
            with contextlib.suppress(OSError):
                run.process.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                run.process.wait(timeout=_LANE_REAP_SECONDS)


def _mark_unreported_lanes(
    reporter: LaneProgressReporter,
    runs: Sequence[_LaneRun],
    commands: Sequence[LaneCommand],
) -> set[str]:
    """Tell the reporter about lanes that never reported, so the summary agrees."""
    reported = {run.name for run in runs if run.exit_code is not None}
    unreported = {command.name for command in commands if command.name not in reported}
    for lane_name in unreported:
        reporter.mark_unreported(lane_name, UNFINISHED_LANE_EXIT_CODE)
    return unreported


def _duration_sidecar_path(durations_dir: Path, lane_name: str) -> Path:
    return durations_dir / f"{lane_filename_token(lane_name)}.json"


def _record_run_durations(
    reporter: LaneProgressReporter,
    store: DurationStore,
    durations_dir: Path,
    shard_parents: Mapping[str, str] | None = None,
    unreported_lanes: AbstractSet[str] = frozenset(),
) -> None:
    parents = dict(shard_parents or {})
    # One shard's files alone would overwrite the whole lane's recorded timings.
    parents_with_unreported_shards = {
        parents[name] for name in unreported_lanes if name in parents
    }
    finished: dict[str, LaneRecord] = {}
    shard_measurements: dict[str, list[LaneRecord]] = {}

    for result in reporter.lane_results():
        if result["name"] in unreported_lanes:
            continue
        if result["duration"] <= 0:
            continue
        measured = lane_record_from_file(
            _duration_sidecar_path(durations_dir, result["name"])
        )
        parent = parents.get(result["name"])
        if parent is not None:
            shard_measurements.setdefault(parent, []).append(measured)
            continue
        # The parent's wall time is authoritative over the child's self-report.
        finished[result["name"]] = replace(
            measured, total=result["duration"], files=tuple(sorted(measured.files))
        )

    for parent, measurements in shard_measurements.items():
        if parent in parents_with_unreported_shards:
            continue
        finished[parent] = _merged_parent_record(measurements)

    if finished:
        store.record(finished)


def _merged_parent_record(measurements: list[LaneRecord]) -> LaneRecord:
    """Fold shard measurements into one whole-lane record."""
    files: dict[str, float] = {}
    for measured in measurements:
        files.update(measured.files)
    startup = max((measured.startup for measured in measurements), default=0.0)
    collect = max((measured.collect for measured in measurements), default=0.0)
    return LaneRecord(
        total=startup + collect + sum(files.values()),
        startup=startup,
        collect=collect,
        files=tuple(sorted(files.items())),
    )


def _run_scheduling_loop(
    work_queue: LaneWorkQueue,
    context: _RunContext,
    runs: list[_LaneRun],
    readers: list[threading.Thread],
) -> None:
    """Launch lanes as worker slots allow and poll until every lane finishes."""
    while not work_queue.is_done():
        for command in work_queue.ready_to_launch():
            run, reader = _launch_single_lane(command, context)
            work_queue.mark_launched(command.name)
            runs.append(run)
            readers.append(reader)

        drain_lane_output_queue(
            context.lane_output_queue, context.reporter, context.presenter
        )
        _record_finished_lanes(runs, context.reporter, work_queue)
        context.presenter.refresh()
        if not work_queue.is_done():
            time.sleep(LANE_POLL_INTERVAL_SECONDS)

    drain_lane_output_queue(
        context.lane_output_queue, context.reporter, context.presenter
    )


def _launch_single_lane(
    command: LaneCommand, context: _RunContext
) -> tuple[_LaneRun, threading.Thread]:
    process = _spawn_lane_subprocess(command, context.durations_dir)
    context.reporter.mark_started(command.name)
    reader = threading.Thread(
        target=stream_lane_output,
        args=(command.name, process, context.lane_output_queue),
        daemon=True,
    )
    reader.start()
    run = _LaneRun(
        name=command.name,
        process=process,
        tolerate_no_tests=command.tolerate_no_tests,
    )
    return run, reader


def _record_finished_lanes(
    runs: list[_LaneRun],
    reporter: LaneProgressReporter,
    work_queue: LaneWorkQueue,
) -> None:
    for run in runs:
        if run.exit_code is not None:
            continue
        return_code = run.process.poll()
        if return_code is None:
            continue
        if run.tolerate_no_tests and return_code == int(ExitCode.NO_TESTS_COLLECTED):
            return_code = 0
        run.exit_code = return_code
        reporter.mark_finished(run.name, return_code)
        work_queue.mark_finished(run.name)


def _spawn_lane_subprocess(
    command: LaneCommand, durations_dir: Path
) -> subprocess.Popen[str]:
    env = os.environ.copy()
    env[TEST_ORCHESTRATION_CHILD_ENV] = ENV_ENABLED
    env[CHILD_DURATIONS_OUT_ENV] = str(
        _duration_sidecar_path(durations_dir, command.name)
    )
    for key, value in command.env_set:
        env[key] = value
    return subprocess.Popen(
        [sys.executable, "-m", "pytest", *command.args],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        # A decode error would kill the reader thread; the lane then blocks on a full pipe.
        errors="replace",
        bufsize=1,
    )


def _print_lane_outputs(reporter: LaneProgressReporter, show_lane_output: bool) -> None:
    for result in reporter.lane_results():
        if not show_lane_output and result["exit_code"] == 0:
            continue
        lane_name = result["name"]
        print(f"\n----- {lane_name} lane output -----")
        print(reporter.lane_output_for(lane_name).rstrip())
        print(f"----- end {lane_name} lane output -----")


def stream_lane_output(
    lane_name: str,
    process: subprocess.Popen[str],
    lane_output_queue: queue.Queue[tuple[str, str]],
) -> None:
    if process.stdout is None:
        return

    for line in process.stdout:
        lane_output_queue.put((lane_name, line))

    process.stdout.close()


def drain_lane_output_queue(
    lane_output_queue: queue.Queue[tuple[str, str]],
    reporter: LaneProgressReporter,
    presenter: LanePresenterDisplay,
) -> None:
    while True:
        try:
            lane_name, line = lane_output_queue.get_nowait()
        except queue.Empty:
            return

        reporter.capture_output_line(lane_name, line)
        presenter.emit_lane_line(lane_name, line)
