"""Behavioral tests for ``--lanes-suggest`` static project scanning."""

from __future__ import annotations

from pathlib import Path

from pytest_lanes.durations import LaneRecord
from pytest_lanes.suggest import (
    format_lane_suggestion,
    format_split_advice,
    scan_project,
)

_CONFTEST_WITH_INFRA = """\
import pytest
from testcontainers.postgres import PostgresContainer
import psycopg


@pytest.fixture(scope="session")
def pg_container():
    yield


@pytest.fixture
def per_test_helper():
    yield
"""


def _write_test_file(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "test_sample.py").write_text(
        "def test_ok():\n    assert True\n", encoding="utf-8"
    )


def test_scan_captures_infrastructure_imports_and_scoped_fixtures(
    tmp_path: Path,
) -> None:
    _write_test_file(tmp_path / "db_tests")
    (tmp_path / "db_tests" / "conftest.py").write_text(
        _CONFTEST_WITH_INFRA, encoding="utf-8"
    )
    _write_test_file(tmp_path / "unit_tests")

    scan = scan_project(tmp_path)

    by_name = {directory.name: directory for directory in scan.directories}
    assert "testcontainers" in by_name["db_tests"].infrastructure_imports
    assert "psycopg" in by_name["db_tests"].infrastructure_imports
    assert by_name["db_tests"].scoped_fixtures == ("pg_container",)
    assert by_name["unit_tests"].infrastructure_imports == ()
    assert by_name["unit_tests"].scoped_fixtures == ()


def test_static_suggestion_is_ascii_for_legacy_windows_consoles(
    tmp_path: Path,
) -> None:
    _write_test_file(tmp_path / "api_tests")
    _write_test_file(tmp_path / "db_tests")

    suggestion = format_lane_suggestion(scan_project(tmp_path))

    assert suggestion.isascii()


def test_suggestion_orders_infrastructure_heavy_lanes_first(tmp_path: Path) -> None:
    _write_test_file(tmp_path / "api_tests")
    _write_test_file(tmp_path / "db_tests")
    (tmp_path / "db_tests" / "conftest.py").write_text(
        _CONFTEST_WITH_INFRA, encoding="utf-8"
    )

    suggestion = format_lane_suggestion(scan_project(tmp_path))

    assert "lanes = db_tests api_tests other" in suggestion
    # Launching a fallback with nothing to claim just wastes a subprocess.
    assert "subprocess_order_standard = db_tests api_tests\n" in suggestion


def test_suggested_fallback_lane_tolerates_having_nothing_to_claim(
    tmp_path: Path,
) -> None:
    _write_test_file(tmp_path / "api_tests")
    _write_test_file(tmp_path / "db_tests")

    suggestion = format_lane_suggestion(scan_project(tmp_path))

    fallback_section = suggestion[suggestion.index("[pytest-lanes:other]") :]
    assert "tolerate_no_tests = true" in fallback_section


def test_root_level_tests_schedule_the_fallback_in_the_suggestion(
    tmp_path: Path,
) -> None:
    _write_test_file(tmp_path / "api_tests")
    _write_test_file(tmp_path / "db_tests")
    (tmp_path / "db_tests" / "conftest.py").write_text(
        _CONFTEST_WITH_INFRA, encoding="utf-8"
    )
    (tmp_path / "test_stray.py").write_text(
        "def test_stray():\n    assert True\n", encoding="utf-8"
    )

    suggestion = format_lane_suggestion(scan_project(tmp_path))

    assert "subprocess_order_standard = db_tests api_tests other" in suggestion


def test_suggestion_is_a_reviewable_ini_block_with_fallback_and_markers(
    tmp_path: Path,
) -> None:
    _write_test_file(tmp_path / "db_tests")
    (tmp_path / "db_tests" / "conftest.py").write_text(
        _CONFTEST_WITH_INFRA, encoding="utf-8"
    )
    _write_test_file(tmp_path / "unit_tests")

    suggestion = format_lane_suggestion(scan_project(tmp_path))

    assert "[pytest-lanes:db_tests]" in suggestion
    assert "classifier_path_prefixes = db_tests/" in suggestion
    assert "testcontainers" in suggestion
    assert "[pytest-lanes:other]" in suggestion
    assert "classifier_fallback = true" in suggestion
    assert "markers =" in suggestion
    assert "--lanes-explain" in suggestion


def test_suggestion_without_a_partition_says_so_instead_of_guessing(
    tmp_path: Path,
) -> None:
    _write_test_file(tmp_path / "only_dir")

    suggestion = format_lane_suggestion(scan_project(tmp_path))

    assert "no test-bearing subdirectory partition" in suggestion
    assert "[pytest-lanes]" not in suggestion


def test_split_advice_halves_the_longest_lane_by_recorded_file_times() -> None:
    records = {
        "db": LaneRecord(
            total=35.0,
            startup=6.0,
            collect=1.0,
            files=(
                ("db/test_a.py", 10.0),
                ("db/test_b.py", 4.0),
                ("db/test_c.py", 8.0),
                ("db/test_d.py", 6.0),
            ),
        ),
        "units": LaneRecord(total=5.0, files=(("u/test_u.py", 5.0),)),
    }

    advice = format_split_advice(records)

    assert "Split advice" in advice
    assert "db" in advice
    # Contiguous halves in recorded order: [a, b] = 14s | [c, d] = 14s.
    assert "db/test_a.py db/test_b.py" in advice
    assert "db/test_c.py db/test_d.py" in advice
    assert "fixed cost" in advice


def test_no_split_advice_when_fixed_cost_dominates() -> None:
    records = {
        "db": LaneRecord(
            total=30.0,
            startup=20.0,
            collect=2.0,
            files=(("db/test_a.py", 4.0), ("db/test_b.py", 4.0)),
        ),
    }

    assert format_split_advice(records) == ""


def test_no_split_advice_without_at_least_two_recorded_files() -> None:
    records = {"db": LaneRecord(total=30.0, files=(("db/test_a.py", 30.0),))}

    assert format_split_advice(records) == ""


def test_suggestion_avoids_colliding_with_an_existing_other_directory(
    tmp_path: Path,
) -> None:
    from pytest_lanes.config import load_lane_config

    _write_test_file(tmp_path / "other")
    _write_test_file(tmp_path / "unit_tests")

    suggestion = format_lane_suggestion(scan_project(tmp_path))
    ini_path = tmp_path / "pytest.ini"
    ini_path.write_text(suggestion + "\n", encoding="utf-8")

    config = load_lane_config(ini_path)
    fallback = config.fallback_lane()
    assert fallback is not None
    assert fallback.name != "other"
    assert config.lane_by_name("other") is not None


def test_suggestion_sanitizes_hyphenated_directory_names_for_markers(
    tmp_path: Path,
) -> None:
    from pytest_lanes.config import load_lane_config

    _write_test_file(tmp_path / "api-tests")
    _write_test_file(tmp_path / "db-tests")

    suggestion = format_lane_suggestion(scan_project(tmp_path))
    ini_path = tmp_path / "pytest.ini"
    ini_path.write_text(suggestion + "\n", encoding="utf-8")

    config = load_lane_config(ini_path)
    api = config.lane_by_name("api_tests")
    assert api is not None
    assert api.marker.isidentifier()
    assert api.classifier_path_prefixes == ("api-tests/",)
    assert api.subprocess_paths == ("api-tests",)


def test_scan_prunes_node_modules_and_virtualenvs_when_searching_conftest(
    tmp_path: Path,
) -> None:
    _write_test_file(tmp_path / "app_tests")
    _write_test_file(tmp_path / "unit_tests")
    nested_nm = tmp_path / "app_tests" / "node_modules" / "pkg"
    nested_nm.mkdir(parents=True)
    (nested_nm / "conftest.py").write_text(_CONFTEST_WITH_INFRA, encoding="utf-8")
    nested_venv = tmp_path / "app_tests" / "myenv"
    nested_venv.mkdir(parents=True)
    (nested_venv / "pyvenv.cfg").write_text("home = x\n", encoding="utf-8")
    (nested_venv / "conftest.py").write_text(_CONFTEST_WITH_INFRA, encoding="utf-8")

    scan = scan_project(tmp_path)
    by_name = {directory.name: directory for directory in scan.directories}

    assert by_name["app_tests"].infrastructure_imports == ()
    assert by_name["app_tests"].scoped_fixtures == ()
