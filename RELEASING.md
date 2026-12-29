# Releasing

A release is a tag push. `.github/workflows/publish.yml` builds the sdist and
wheel and uploads them to PyPI through
[Trusted Publishing](https://docs.pypi.org/trusted-publishers/): PyPI trusts
the workflow's identity directly, so no API token exists anywhere in this
repository.

## Before you tag

1. **The full suite is green:** `pytest -q` (if a released copy of
   `pytest-lanes` is installed in the same environment, set `PYTHONPATH=src`
   first so tests import the working tree).
2. **Lint, format, and typing are clean:**
   `ruff check src tests`, `ruff format --check src tests`, and
   `mypy src/pytest_lanes`.
3. **`__version__` in `src/pytest_lanes/__init__.py` is the version you are
   shipping.** Hatch reads it as the single source, and the publish workflow
   refuses a tag that disagrees with it.
4. **`CHANGELOG.md`'s top section is `## <version> - <date>`,** with today's
   date.

## Publish

Bump `__version__` and date the CHANGELOG's top section in the same commit,
then:

```powershell
git push origin main
git tag -a v0.3.3 -m "0.3.3"
git push origin v0.3.3
```

`gh run watch` or the Actions tab shows the rest. Versions that reach PyPI are
permanent; re-uploading an existing version is refused.

## Trusted publisher configuration

On PyPI, under **Account settings > Publishing**, this package uses a trusted
publisher with:

| Field | Value |
| --- | --- |
| PyPI project | `pytest-lanes` |
| Publisher | GitHub |
| Owner | `HuzPro` |
| Repository | `pytest-lanes` |
| Workflow | `publish.yml` |
| Environment | `pypi` |

## After publishing

1. Cut a GitHub release against the tag, with the CHANGELOG section as its body.
2. Verify in a fresh virtual environment that has never seen this repository:
   `pip install pytest-lanes[rich]` followed by a real smoke run (for example
   `pytest --lanes-suggest` and a two-lane `--lanes-auto` run), not just an
   import.
