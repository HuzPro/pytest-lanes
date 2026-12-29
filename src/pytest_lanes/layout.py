"""Where a project keeps its tests: the shared test-bearing-directory rules."""

from __future__ import annotations

import os
from fnmatch import fnmatch
from pathlib import Path

_TEST_FILE_PATTERNS = ("test_*.py", "*_test.py")
_VIRTUALENV_MARKER = "pyvenv.cfg"
_PYCACHE_DIR = "__pycache__"
# pytest's default norecursedirs: it never collects tests from these.
_NEVER_COLLECTED_DIRS = (
    "*.egg",
    ".*",
    "_darcs",
    "build",
    "CVS",
    "dist",
    "node_modules",
    "venv",
    "{arch}",
    _PYCACHE_DIR,
)


def is_lane_candidate_directory(directory: Path) -> bool:
    return not _is_never_collected(directory)


def is_test_filename(filename: str) -> bool:
    return any(fnmatch(filename, pattern) for pattern in _TEST_FILE_PATTERNS)


def contains_test_files(directory: Path) -> bool:
    """Whether pytest would find a test file anywhere under ``directory``."""
    for current, subdirectories, filenames in os.walk(directory):
        if any(is_test_filename(filename) for filename in filenames):
            return True
        # Pruning also keeps --lanes-auto from walking all of node_modules each run.
        subdirectories[:] = [
            name
            for name in subdirectories
            if not _is_never_collected(Path(current) / name)
        ]
    return False


def _is_never_collected(directory: Path) -> bool:
    return (
        any(fnmatch(directory.name, pattern) for pattern in _NEVER_COLLECTED_DIRS)
        or (directory / _VIRTUALENV_MARKER).exists()
    )


def has_root_level_test_files(rootpath: Path) -> bool:
    """Whether test files sit directly in ``rootpath``, outside any lane."""
    return any(
        is_test_filename(entry.name) for entry in rootpath.iterdir() if entry.is_file()
    )


def test_bearing_subdirectories(rootpath: Path) -> tuple[Path, ...]:
    """The immediate subdirectories a lane could be built from, sorted by name."""
    return tuple(
        directory
        for directory in sorted(rootpath.iterdir(), key=lambda entry: entry.name)
        if directory.is_dir()
        and is_lane_candidate_directory(directory)
        and contains_test_files(directory)
    )


def conftest_files_under(directory: Path) -> tuple[Path, ...]:
    """Every ``conftest.py`` under ``directory``, skipping uncollected dirs."""
    found: list[Path] = []
    for current, subdirectories, filenames in os.walk(directory):
        subdirectories[:] = sorted(
            name
            for name in subdirectories
            if not _is_never_collected(Path(current) / name)
        )
        if "conftest.py" in filenames:
            found.append(Path(current) / "conftest.py")
    return tuple(sorted(found))
