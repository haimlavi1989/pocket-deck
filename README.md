```markdown
# Pocket Deck

** 
Turn a smartphone or tablet on your local network into a low-latency, context-aware macro deck and audio/media controller.
**

Pocket Deck pairs a touch-friendly web/PWA console (static/index.html) with a Python FastAPI backend over WebSockets and REST. It synchronizes live system volume, microphone mute state, active output device, Windows media playback state, keyboard layout, CPU/RAM utilization, and foreground application profiles.

---

## Features

Context-Aware Auto-Profiles: Detects the active Windows foreground process (GetForegroundWindow) and switches button layouts for apps such as Cursor/VS Code, browsers, and Windows Terminal, with manual pinning (AUTO / PIN).

Two-Way Windows Audio (pycaw): Capacitive vertical volume fader, microphone mute toggle with live state badge, and output device cycling (Speakers / Headphones).

Live Media Transport (Windows SMTC): Reads system playback state via WinRT and toggles Play/Pause and track controls.

Generic OS Keyboard Layout Switcher: Queries installed system keyboard layouts dynamically (GetKeyboardLayoutList + GetLocaleInfoW), displays the active ISO code (EN, HE, etc.), switches layouts via WM_INPUTLANGCHANGEREQUEST, and supports per-profile preferred_language.

Live System Telemetry: Streams CPU and RAM percentages over WebSocket.

Offline LAN UI: Lucide icons are vendored locally in static/vendor/lucide.min.js with no external CDN dependency at runtime.

Local Pairing & Access Controls: Generates a 256-bit local pairing token and terminal QR code, verifying HTTP and WebSocket access with hmac.compare_digest and an anti-CSRF header.

---

## Architecture

server.py — FastAPI HTTP/WebSocket layer, mtime-cached config loader, atomic context updates, and parallel state broadcaster.

security.py — Pairing token lifecycle, constant-time verification, anti-CSRF guard, and listen-port detection.

models.py — Pydantic v2 schema validation, URL scheme allowlisting, profile matching, and cyclic macro detection.

registry.py — CommandRegistry separating built-in hardware commands from user-configured actions.

actions.py — OS action executors (hotkey, url, app, lock, macro).

audio_manager.py — Windows Core Audio (pycaw) controller with COM lifecycle scoping.

media_manager.py — Windows SMTC (winrt) session state and transport controls.

language_manager.py — Generic 64-bit HKL keyboard layout inspector and switcher.

context_monitor.py — Foreground window detection and psutil telemetry.

## Quickstart
```bash
1. Clone & Install
Clone this repository and install dependencies inside a virtual environment:

python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# Linux / macOS:
# source .venv/bin/activate

pip install -e .


2. Run & Pair Your Device
Start the server on your local network:
uvicorn server:app --host 0.0.0.0 --port 8000

3. Scan the QR code printed in the terminal from a device on the same Wi-Fi network, then add the page to the home screen for full-screen PWA mode.

4. Optional silent startup on Windows: run start_silent.vbs (or place a shortcut in shell:startup).

Security Note
Pocket Deck is designed for trusted local networks. By default it serves plaintext HTTP on LAN and transmits the pairing token in the initial QR query string and WebSocket handshake. Do not expose port 8000 directly to the public internet; use TLS termination (such as Tailscale or a local HTTPS reverse proxy) if operating on untrusted networks. See SECURITY.md for the full threat model.


Development & Quality Checks

pip install -e ".[dev]"
ruff format --check .
ruff check .
mypy --platform linux .
mypy --platform win32 .
pytest -vv --tb=short

License
MIT — see LICENSE.
```
