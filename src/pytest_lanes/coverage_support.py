"""Per-lane coverage data files and parent-side report generation."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from pytest_lanes.constants import lane_filename_token

COVERAGE_DATA_ENV = "COVERAGE_FILE"

_COV_FLAG = "--cov"
_COV_REPORT_FLAG = "--cov-report"
_COV_CONFIG_FLAG = "--cov-config"
_COV_APPEND_FLAG = "--cov-append"
_COV_FAIL_UNDER_FLAG = "--cov-fail-under"
_NO_COV_FLAG = "--no-cov"
_VALUE_SEPARATOR = "="
_OPTION_SEPARATOR = "-"
# ``coverage combine`` discovers parallel data files by this prefix.
_DATA_FILE_PREFIX = ".coverage."
_DESTINATION_SEPARATOR = ":"
_OUTPUT_FILE_FLAG = "-o"
_OUTPUT_DIRECTORY_FLAG = "-d"


def is_coverage_requested(args: tuple[str, ...]) -> bool:
    if _NO_COV_FLAG in args:
        return False
    return any(_is_coverage_option(arg) for arg in args)


def lane_coverage_env(lane_name: str, data_dir: Path) -> tuple[tuple[str, str], ...]:
    """The environment override that isolates one lane's measurements."""
    data_file = data_dir / f"{_DATA_FILE_PREFIX}{lane_filename_token(lane_name)}"
    return ((COVERAGE_DATA_ENV, str(data_file)),)


def args_without_coverage_reports(args: tuple[str, ...]) -> tuple[str, ...]:
    """The child argv with every report request removed, measurement intact."""
    return _strip_option_requests(args, _COV_REPORT_FLAG)


def args_without_coverage_fail_under(args: tuple[str, ...]) -> tuple[str, ...]:
    """The child argv with ``--cov-fail-under`` removed so partial lanes do not fail."""
    return _strip_option_requests(args, _COV_FAIL_UNDER_FLAG)


def requested_coverage_reports(args: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(request.value for request in _option_requests(args, _COV_REPORT_FLAG))


def coverage_config_path(args: tuple[str, ...]) -> str | None:
    return _last_option_value(args, _COV_CONFIG_FLAG)


def is_coverage_append_requested(args: tuple[str, ...]) -> bool:
    return _COV_APPEND_FLAG in args


def coverage_fail_under(args: tuple[str, ...]) -> str | None:
    return _last_option_value(args, _COV_FAIL_UNDER_FLAG)


def coverage_report_command(report: str) -> tuple[str, ...] | None:
    """The ``coverage`` argv tail that produces one pytest-cov report."""
    kind_name, _, destination = report.partition(_DESTINATION_SEPARATOR)
    kind = _REPORT_KINDS.get(kind_name)
    if kind is None:
        return None
    if not destination:
        return kind.command
    if not kind.destination_flag:
        return None
    return (*kind.command, kind.destination_flag, destination)


@dataclass(frozen=True)
class _ReportKind:
    """How one pytest-cov report kind is spelled as a coverage command."""

    command: tuple[str, ...]
    destination_flag: str = ""


_REPORT_KINDS: Mapping[str, _ReportKind] = {
    # pytest-cov reads a bare "--cov-report=" as no-report; drop empty specs first.
    "": _ReportKind(("report",)),
    "term": _ReportKind(("report",)),
    "term-missing": _ReportKind(("report", "--show-missing")),
    "xml": _ReportKind(("xml",), _OUTPUT_FILE_FLAG),
    "json": _ReportKind(("json",), _OUTPUT_FILE_FLAG),
    "lcov": _ReportKind(("lcov",), _OUTPUT_FILE_FLAG),
    "html": _ReportKind(("html",), _OUTPUT_DIRECTORY_FLAG),
    "annotate": _ReportKind(("annotate",), _OUTPUT_DIRECTORY_FLAG),
}


@dataclass(frozen=True)
class _OptionRequest:
    """One option occurrence: what value it carries, and which argv indices it spans."""

    token_indices: tuple[int, ...]
    value: str


def _strip_option_requests(args: tuple[str, ...], flag: str) -> tuple[str, ...]:
    dropped = {
        index
        for request in _option_requests(args, flag)
        for index in request.token_indices
    }
    return tuple(arg for index, arg in enumerate(args) if index not in dropped)


def _last_option_value(args: tuple[str, ...], flag: str) -> str | None:
    requests = _option_requests(args, flag)
    if not requests:
        return None
    value = requests[-1].value.strip()
    return value or None


def _option_requests(args: tuple[str, ...], flag: str) -> tuple[_OptionRequest, ...]:
    """Locate every occurrence of ``flag``, in the order the user wrote them."""
    joined_prefix = f"{flag}{_VALUE_SEPARATOR}"
    requests: list[_OptionRequest] = []
    skip_next = False
    for index, arg in enumerate(args):
        if skip_next:
            skip_next = False
            continue
        if arg == flag:
            request = _separate_token_request(args, index)
            requests.append(request)
            skip_next = len(request.token_indices) > 1
        elif arg.startswith(joined_prefix):
            requests.append(_OptionRequest((index,), arg[len(joined_prefix) :]))
    return tuple(requests)


def _separate_token_request(args: tuple[str, ...], flag_index: int) -> _OptionRequest:
    """Claim the following token as the value, the way argparse would."""
    value_index = flag_index + 1
    if value_index >= len(args):
        return _OptionRequest((flag_index,), "")
    return _OptionRequest((flag_index, value_index), args[value_index])


def _is_coverage_option(arg: str) -> bool:
    """Whether one token is a pytest-cov option."""
    if arg == _COV_FLAG:
        return True
    return arg.startswith(
        (f"{_COV_FLAG}{_VALUE_SEPARATOR}", f"{_COV_FLAG}{_OPTION_SEPARATOR}")
    )
