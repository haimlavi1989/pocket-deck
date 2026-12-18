# Contributing to Pocket Deck

Thanks for your interest in contributing to Pocket Deck.

## Development Setup

1. Fork and clone the repository.
2. Create and activate a Python 3.11+ virtual environment.
3. Install the project with development tools:

```bash
pip install -e ".[dev]"
```

4. Install the git hooks, so fast checks run on every commit:

```bash
pip install pre-commit
pre-commit install
```

The hooks run Ruff (Python lint and format), Biome (web UI JavaScript lint and format) and basic file checks. Run them on everything with `pre-commit run --all-files`. mypy and the test suite are slower, so they stay in CI and in the checks below.

## Local Quality Gates

All pull requests are verified by GitHub Actions on Linux, Windows and macOS (Python 3.11 and 3.12). Run the same checks locally before pushing:

```bash
ruff format --check .
ruff check .
mypy --platform linux .
mypy --platform win32 .
mypy --platform darwin .
pytest -vv --tb=short
```

CI does not cover everything that matters on real hardware. [TESTING.md](TESTING.md) lists what each CI job proves, what it cannot prove, and a manual check for macOS.

## Pull Request Workflow

1. Create a focused branch from `main` (e.g., `fix/...`, `feat/...`, `docs/...`, `refactor/...`).
2. Keep changes scoped to a single concern and add or update unit tests for any behavioral change.
3. Avoid depending on the real `config.json` or live host hardware in unit tests; use isolated temporary fixtures and mocks.
4. Open a pull request describing **what** changed, **why**, and **how it was tested**. For a change to Linux or macOS behaviour, say whether it was tried on a real machine or only in CI.

## Coding Conventions

- Maintain full type annotations compatible with `mypy --strict` on both Linux and Windows (`--platform linux` and `--platform win32`).
- Use `logging` instead of silent `except Exception: pass` blocks.
- Keep the web UI offline-capable: do not add runtime external CDN scripts or render untrusted/config strings with `innerHTML`.

## Security Reports

Do not open public issues for security vulnerabilities. Follow the reporting guidance in [SECURITY.md](SECURITY.md).
