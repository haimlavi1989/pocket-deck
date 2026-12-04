# Contributing to Pocket Deck

Thank you for your interest in improving Pocket Deck!

## Architecture Overview

Pocket Deck is structured around strict separation between transport, validation, and platform execution:

- `server.py` — FastAPI HTTP/WebSocket transport layer and background state broadcaster.
- `security.py` — Cryptographic pairing token lifecycle, constant-time verification, and anti-CSRF guards.
- `models.py` — Pydantic v2 schemas for `config.json`, profile matching, and cyclic macro detection.
- `registry.py` — `CommandRegistry` decoupling built-in hardware commands from user-configured actions.
- `actions.py` — Cross-platform action execution (Win32 `keybd_event`, `ShellExecute`, macOS/Linux fallbacks).
- `audio_manager.py` — Windows Core Audio (`pycaw`) controller with thread-safe COM scoping.
- `media_manager.py` — Windows SMTC (`winrt`) live playback session state and transport controls.
- `context_monitor.py` — Foreground process detection (`GetForegroundWindow`) and live CPU/RAM telemetry.

## Local Development Setup

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate | Linux/macOS: source .venv/bin/activate
pip install -e ".[dev]"