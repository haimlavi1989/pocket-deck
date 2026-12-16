# Pocket Deck: rules for coding agents

Read this file before changing anything. [CONTRIBUTING.md](CONTRIBUTING.md) has the same
quality gates for human contributors, and [docs/DESIGN.md](docs/DESIGN.md) has the design
decisions. Do not weaken either to make a change pass.

## What this is

A local-network control deck: a FastAPI server on the computer, a phone PWA as the deck.
OS-specific work (keys, audio, media, foreground window) sits behind the protocols in
`src/pocket_deck/backends/protocols.py`. Windows has a full backend; Linux and macOS are
being added. `backends/null.py` is the fallback where a feature is not supported.

## Commands

Python 3.11+. Install with `pip install -e ".[dev]"`, then:

- Format check: `ruff format --check .`
- Lint: `ruff check .`
- Types: `mypy --platform linux .`, `mypy --platform win32 .` and `mypy --platform darwin .`
- Tests: `pytest -vv --tb=short --cov=pocket_deck --cov-fail-under=80`

Run all of them before every commit. CI runs them on Linux, Windows and macOS with
Python 3.11 and 3.12, plus a packaging smoke test.

## Testing reality

- The owner tests by hand on Windows only. There is no Mac or Linux machine to try a change
  on.
- CI proves that code imports, type-checks and passes unit tests on each OS. It does not
  prove that keys, audio or media work on a real desktop.
- macOS is checked by hand on a real Mac at the end, before a release. Any change to a
  macOS backend must say in its PR what that manual check has to cover.
- Unit tests never depend on the real `config.json` or on live hardware. Use temporary
  fixtures and mocks, as the existing tests do.

## Boundaries

Always:
- Work on a branch from `main` (`feat/`, `fix/`, `docs/`, `refactor/`) and open a pull
  request. One concern per PR.
- Add or update a test for every change in behavior.
- Keep OS-specific code inside its backend. Shared code must import and type-check on all
  three platforms.
- In the PR description, say what changed, why, what was verified and how (command and
  result), and what still needs a manual check on which OS.

Ask the owner first:
- Before adding a dependency, especially a platform-specific one.
- Before changing the auth model, the token, or anything in `security.py` (see ADR-01).
- Before changing a backend protocol, since every OS backend must follow it.

Never:
- Push to `main`, or merge any PR. The owner merges.
- Commit tokens or a real `config.json`.
- Add runtime CDN scripts to the web UI, or render config or untrusted strings with
  `innerHTML`.
- Use a bare `except Exception: pass`. Log the error.
- Skip, delete or loosen a test, the coverage floor, a lint rule or a type check to make CI
  pass.
