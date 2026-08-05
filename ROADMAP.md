# Roadmap

Direction: the two things that matter most, in order, are (1) verifiable
speedup and (2) ease of use: "drop in, immediate speed boost." Every item
below serves one of those.

## Planned

- Per-lane OS gating (`requires_os`).

## Shipped

The bounded worker pool, trust and debugging DX (`--lanes-explain`, live
ETA, reproduce hints), zero-config lanes (`--lane-def`, `--lanes-auto`),
the duration cache with longest-first scheduling, `--lanes-suggest`
(static and duration-balanced), lane sharding, in-lane xdist, and
`pyproject.toml` configuration are all documented per release in
[CHANGELOG.md](CHANGELOG.md).

Non-goals, so they are not re-litigated: positional lane syntax like
`pytest tests/acceptance:lane-name` (the colon collides with pytest's
`file.py::test` node-id convention), resolving the real fixture-request
graph in `--lanes-suggest` (the static scan is a starting point, not an
oracle), and live shard migration (plans stay static and deterministic).
