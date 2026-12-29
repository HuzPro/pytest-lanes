"""Behavioral tests for the bounded lane scheduler."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from pytest_lanes import executor
from pytest_lanes.durations import InMemoryDurationStore
from pytest_lanes.lanes import LaneCommand
from pytest_lanes.reporter import LaneProgressReporter
from pytest_lanes.scheduler import (
    DeclaredOrderPolicy,
    LaneWorkQueue,
    LongestFirstPolicy,
    detected_cpu_count,
    ordering_policy_for,
    resolve_max_workers,
)


def _commands(*names: str) -> list[LaneCommand]:
    return [LaneCommand(name=name, args=(".",)) for name in names]


def test_ready_lanes_are_capped_by_max_workers() -> None:
    work_queue = LaneWorkQueue(
        commands=_commands("postgres", "redis", "other"),
        max_workers=2,
        policy=DeclaredOrderPolicy(),
    )

    ready = work_queue.ready_to_launch()

    assert [command.name for command in ready] == ["postgres", "redis"]


def test_finishing_a_lane_releases_a_slot_for_the_next_pending_lane() -> None:
    work_queue = LaneWorkQueue(
        commands=_commands("postgres", "redis", "other"),
        max_workers=2,
        policy=DeclaredOrderPolicy(),
    )
    for command in work_queue.ready_to_launch():
        work_queue.mark_launched(command.name)

    assert work_queue.ready_to_launch() == ()

    work_queue.mark_finished("postgres")

    assert [command.name for command in work_queue.ready_to_launch()] == ["other"]


def test_max_workers_at_or_above_lane_count_launches_everything_at_once() -> None:
    work_queue = LaneWorkQueue(
        commands=_commands("postgres", "redis", "other"),
        max_workers=8,
        policy=DeclaredOrderPolicy(),
    )

    ready = work_queue.ready_to_launch()

    assert [command.name for command in ready] == ["postgres", "redis", "other"]


def test_queue_is_done_only_after_every_lane_finishes() -> None:
    work_queue = LaneWorkQueue(
        commands=_commands("postgres", "other"),
        max_workers=2,
        policy=DeclaredOrderPolicy(),
    )
    for command in work_queue.ready_to_launch():
        work_queue.mark_launched(command.name)

    work_queue.mark_finished("postgres")
    assert not work_queue.is_done()

    work_queue.mark_finished("other")
    assert work_queue.is_done()


def test_cli_max_workers_overrides_ini_which_overrides_detected_cpu_count() -> None:
    assert resolve_max_workers(cli_value=3, config_value=5, detected=8) == 3
    assert resolve_max_workers(cli_value=None, config_value=5, detected=8) == 5
    assert resolve_max_workers(cli_value=None, config_value=None, detected=8) == 8


def test_non_positive_max_workers_is_rejected() -> None:
    with pytest.raises(pytest.UsageError, match="positive"):
        resolve_max_workers(cli_value=0, config_value=None, detected=8)


def test_detected_cpu_count_reports_at_least_one_core() -> None:
    with patch("os.cpu_count", return_value=None):
        assert detected_cpu_count() == 1


def test_longest_first_policy_orders_known_lanes_by_recorded_duration() -> None:
    policy = LongestFirstPolicy({"fast": 2.0, "slow": 30.0, "mid": 10.0})

    ordered = policy.ordered(_commands("fast", "mid", "slow"))

    assert [command.name for command in ordered] == ["slow", "mid", "fast"]


def test_longest_first_policy_launches_unrecorded_lanes_first() -> None:
    policy = LongestFirstPolicy({"known": 5.0})

    ordered = policy.ordered(_commands("known", "new_a", "new_b"))

    # An unmeasured lane may be the longest; start it early.
    assert [command.name for command in ordered] == ["new_a", "new_b", "known"]


def test_ordering_policy_is_longest_first_only_when_data_exists() -> None:
    assert isinstance(ordering_policy_for({}), DeclaredOrderPolicy)
    assert isinstance(ordering_policy_for({"db": 1.0}), LongestFirstPolicy)


class _FakeProcess:
    def __init__(self, exit_code: int) -> None:
        self._exit_code = exit_code

    def poll(self) -> int:
        return self._exit_code


def test_tolerant_lane_treats_no_tests_collected_exit_as_success() -> None:
    reporter = LaneProgressReporter(clock=lambda: 0.0)
    reporter.register_lanes(["other"])
    reporter.mark_started("other")
    run = executor._LaneRun(
        name="other", process=_FakeProcess(5), tolerate_no_tests=True
    )
    work_queue = LaneWorkQueue(
        commands=_commands("other"), max_workers=1, policy=DeclaredOrderPolicy()
    )
    work_queue.mark_launched("other")

    executor._record_finished_lanes([run], reporter, work_queue)

    assert run.exit_code == 0
    assert reporter.lane_results()[0]["exit_code"] == 0


def test_run_exit_code_is_zero_when_every_lane_passed() -> None:
    runs = [
        executor._LaneRun(name="db", process=_FakeProcess(0), exit_code=0),
        executor._LaneRun(name="other", process=_FakeProcess(0), exit_code=0),
    ]

    assert executor._run_exit_code(runs, expected_lane_count=2) == 0


def test_run_exit_code_reports_the_worst_lane_failure() -> None:
    runs = [
        executor._LaneRun(name="db", process=_FakeProcess(0), exit_code=0),
        executor._LaneRun(name="other", process=_FakeProcess(1), exit_code=1),
    ]

    assert executor._run_exit_code(runs, expected_lane_count=2) == 1


def test_run_exit_code_fails_when_a_lane_never_reported_an_exit_code() -> None:
    runs = [
        executor._LaneRun(name="db", process=_FakeProcess(0), exit_code=0),
        executor._LaneRun(name="stuck", process=_FakeProcess(0), exit_code=None),
    ]

    assert executor._run_exit_code(runs, expected_lane_count=2) != 0


def test_run_exit_code_fails_when_a_planned_lane_never_launched() -> None:
    runs = [executor._LaneRun(name="db", process=_FakeProcess(0), exit_code=0)]

    assert executor._run_exit_code(runs, expected_lane_count=2) != 0


def test_run_exit_code_is_zero_when_no_lanes_were_planned() -> None:
    assert executor._run_exit_code([], expected_lane_count=0) == 0


def test_summary_and_exit_code_agree_that_an_unreported_lane_failed() -> None:
    reporter = LaneProgressReporter(clock=lambda: 0.0)
    reporter.register_lanes(["db", "stuck"])
    reporter.mark_started("db")
    reporter.mark_started("stuck")
    reporter.mark_finished("db", exit_code=0)
    runs = [executor._LaneRun(name="db", process=_FakeProcess(0), exit_code=0)]

    executor._mark_unreported_lanes(reporter, runs, _commands("db", "stuck"))

    outcomes = {
        result["name"]: result["exit_code"] for result in reporter.lane_results()
    }
    assert outcomes["db"] == 0
    assert outcomes["stuck"] != 0
    assert "FAIL" in reporter.build_summary(wall_seconds=1.0)


def test_an_unreported_lane_is_not_recorded_in_the_duration_store(
    tmp_path: Path,
) -> None:
    now = {"value": 0.0}
    reporter = LaneProgressReporter(clock=lambda: now["value"])
    reporter.register_lanes(["db", "stuck"])
    reporter.mark_started("db")
    reporter.mark_started("stuck")
    now["value"] = 5.0
    reporter.mark_finished("db", exit_code=0)
    runs = [executor._LaneRun(name="db", process=_FakeProcess(0), exit_code=0)]
    unreported = executor._mark_unreported_lanes(
        reporter, runs, _commands("db", "stuck")
    )
    store = InMemoryDurationStore()

    executor._record_run_durations(
        reporter, store, tmp_path, unreported_lanes=unreported
    )

    assert "db" in store.recorded_lane_records()
    assert "stuck" not in store.recorded_lane_records()


def test_intolerant_lane_keeps_no_tests_collected_as_a_failure() -> None:
    reporter = LaneProgressReporter(clock=lambda: 0.0)
    reporter.register_lanes(["db"])
    reporter.mark_started("db")
    run = executor._LaneRun(name="db", process=_FakeProcess(5), tolerate_no_tests=False)
    work_queue = LaneWorkQueue(
        commands=_commands("db"), max_workers=1, policy=DeclaredOrderPolicy()
    )
    work_queue.mark_launched("db")

    executor._record_finished_lanes([run], reporter, work_queue)

    assert run.exit_code == 5


def test_staging_directories_are_removed_even_when_the_run_is_interrupted(
    monkeypatch,
) -> None:
    created: list[Path] = []
    real_mkdtemp = executor.tempfile.mkdtemp

    def tracking_mkdtemp(*args, **kwargs) -> str:
        path = real_mkdtemp(*args, **kwargs)
        created.append(Path(path))
        return path

    def interrupted_loop(*args, **kwargs) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(executor.tempfile, "mkdtemp", tracking_mkdtemp)
    monkeypatch.setattr(executor, "_run_scheduling_loop", interrupted_loop)

    with pytest.raises(KeyboardInterrupt):
        executor.run_lane_commands(_commands("db"), max_workers=1)

    assert len(created) == 2
    assert not any(path.exists() for path in created)


def test_a_lane_killed_by_a_signal_fails_the_run() -> None:
    # POSIX reports death by signal as a negative code; SIGKILL from an OOM killer is -9.
    runs = [
        executor._LaneRun(name="db", process=_FakeProcess(0), exit_code=0),
        executor._LaneRun(name="other", process=_FakeProcess(-9), exit_code=-9),
    ]

    assert executor._run_exit_code(runs, expected_lane_count=2) > 0


class _StillRunningProcess:
    def __init__(self) -> None:
        self.terminated = False

    def poll(self) -> int | None:
        return -15 if self.terminated else None

    def terminate(self) -> None:
        self.terminated = True

    def wait(self, timeout: float | None = None) -> int:
        return -15

    def kill(self) -> None:
        self.terminated = True


def test_interrupting_the_run_stops_every_lane_still_running(monkeypatch) -> None:
    process = _StillRunningProcess()

    def interrupted_loop(work_queue, context, runs, readers) -> None:
        runs.append(executor._LaneRun(name="db", process=process))
        raise KeyboardInterrupt

    monkeypatch.setattr(executor, "_run_scheduling_loop", interrupted_loop)

    with pytest.raises(KeyboardInterrupt):
        executor.run_lane_commands(_commands("db"), max_workers=1)

    assert process.terminated


def test_a_sharded_lane_with_an_unreported_shard_keeps_its_previous_record(
    tmp_path: Path,
) -> None:
    # One shard's files alone would overwrite the whole lane's timings.
    reporter = LaneProgressReporter(clock=lambda: 0.0)
    reporter.register_lanes(["db~1of2", "db~2of2"])
    reporter.mark_started("db~1of2")
    reporter.mark_started("db~2of2")
    reporter._lanes["db~1of2"].duration = 3.0
    reporter._lanes["db~2of2"].duration = 3.0
    (tmp_path / "db_1of2.json").write_text(
        '{"total": 3.0, "files": {"tests/db/test_a.py": 2.0}}', encoding="utf-8"
    )
    store = InMemoryDurationStore()

    executor._record_run_durations(
        reporter,
        store,
        tmp_path,
        shard_parents={"db~1of2": "db", "db~2of2": "db"},
        unreported_lanes={"db~2of2"},
    )

    assert "db" not in store.recorded_lane_records()


def test_lanes_that_ignore_terminate_share_one_grace_period_and_are_reaped(
    monkeypatch,
) -> None:
    clock = {"now": 0.0}
    monkeypatch.setattr(executor.time, "monotonic", lambda: clock["now"])

    class _Stubborn:
        def __init__(self) -> None:
            self.wait_timeouts: list[float | None] = []
            self.killed = False

        def poll(self) -> int | None:
            return None

        def terminate(self) -> None:
            pass

        def wait(self, timeout: float | None = None) -> int:
            self.wait_timeouts.append(timeout)
            if not self.killed:
                clock["now"] += timeout or 0.0
                raise executor.subprocess.TimeoutExpired("pytest", timeout)
            return -9

        def kill(self) -> None:
            self.killed = True

    processes = [_Stubborn(), _Stubborn()]
    runs = [
        executor._LaneRun(name=f"lane{index}", process=process)
        for index, process in enumerate(processes)
    ]

    executor._stop_running_lanes(runs)

    first, second = processes
    assert first.wait_timeouts[0] == executor._LANE_STOP_GRACE_SECONDS
    assert second.wait_timeouts[0] == 0.0
    assert all(process.killed for process in processes)
    assert all(len(process.wait_timeouts) == 2 for process in processes)


def test_duration_sidecar_filename_sanitizes_windows_unsafe_lane_names(
    tmp_path: Path,
) -> None:
    reporter = LaneProgressReporter(clock=lambda: 0.0)
    reporter.register_lanes(["db:pg"])
    reporter.mark_started("db:pg")
    reporter._lanes["db:pg"].duration = 4.0
    (tmp_path / "db_pg.json").write_text(
        '{"total": 4.0, "files": {"db/test_pg.py": 3.0}}', encoding="utf-8"
    )
    store = InMemoryDurationStore()

    executor._record_run_durations(reporter, store, tmp_path)

    records = store.recorded_lane_records()
    assert dict(records["db:pg"].files) == {"db/test_pg.py": 3.0}
