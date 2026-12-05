# Pocket Deck

Local-network macro deck and system controller that turns a smartphone or tablet into a low-latency touch console for a desktop workstation.

[![CI](https://github.com/haimlavi1989/pocket-deck/actions/workflows/ci.yml/badge.svg)](https://github.com/haimlavi1989/pocket-deck/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)
![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)

Pocket Deck pairs a mobile-first web/PWA interface (`static/index.html`) with a Python FastAPI backend over REST and WebSockets. It synchronizes master volume, microphone mute state, active audio output, Windows media transport (SMTC), foreground app profiles, keyboard layout, and CPU/RAM telemetry in real time.

<!-- Add a UI screenshot at docs/assets/preview.png and reference it here. -->

## Platform Support

| Capability | Windows | macOS | Linux |
| :--- | :--- | :--- | :--- |
| Web UI, REST/WebSocket API, URLs, Hotkeys, App Launch | Full | Partial | Partial |
| Live CPU & RAM Telemetry (`psutil`) | Full | Full | Full |
| Two-Way Audio (`pycaw`: volume, mic mute, output switch) | Full | Stub / Not yet supported | Stub / Not yet supported |
| Media Transport (`WinRT SMTC` + `SendInput`) | Full | Stub / Not yet supported | Stub / Not yet supported |
| Foreground Auto-Profiles (`GetForegroundWindow`) | Full | Stub / Not yet supported | Stub / Not yet supported |
| Keyboard Layout Switcher (`GetKeyboardLayoutList` / 64-bit HKL) | Full | Stub / Not yet supported | Stub / Not yet supported |

## Architecture

```mermaid
flowchart LR
    UI["Mobile / Tablet PWA<br/>static/index.html + local Lucide"]
    API["FastAPI Server<br/>server.py + security.py"]
    CFG["Config Validator<br/>models.py + mtime cache"]
    REG["CommandRegistry<br/>registry.py"]
    ACT["Action Executor<br/>actions.py"]
    SYS["System Controllers<br/>audio / media / language / monitor"]

    UI <-->|"REST + WebSocket (LAN)"| API
    API --> CFG
    API --> REG
    REG --> ACT
    API <-->|"0.6s poll & hardware commands"| SYS
```

### Module Overview

- `server.py` — FastAPI routes, WebSocket state broadcasting (parallel with per-client timeout), mtime-cached config reloading, and background monitor loop.
- `security.py` — Pairing token persistence, `hmac.compare_digest` verification, anti-CSRF header guard, and terminal QR banner.
- `models.py` — Pydantic v2 schemas, URL scheme allowlisting (`http`, `https`, `ms-settings`), profile matching, and cyclic macro validation.
- `registry.py` — `CommandRegistry` routing built-in hardware commands and config-defined button actions.
- `actions.py` — OS-level execution for `hotkey`, `url`, `app`, `lock`, and `macro` actions.
- `audio_manager.py` — Windows Core Audio (`pycaw`) controller with scoped COM initialization.
- `media_manager.py` — Windows SMTC (`winrt`) session reader and transport controls.
- `language_manager.py` — Generic 64-bit HKL keyboard layout inspector and switcher.
- `context_monitor.py` — Foreground process detection and `psutil` system telemetry.

## Quick Start

1. Clone the repository and create a virtual environment:

```bash
git clone https://github.com/haimlavi1989/pocket-deck.git
cd pocket-deck
python -m venv .venv
```

2. Activate the virtual environment and install dependencies:

```powershell
# Windows PowerShell
.venv\Scripts\Activate.ps1
pip install -e .
```

```bash
# macOS / Linux
source .venv/bin/activate
pip install -e .
```

3. Start the server on your local network:

```bash
uvicorn server:app --host 0.0.0.0 --port 8000
```

4. Scan the terminal QR code from a phone or tablet on the same Wi-Fi network, then add the page to your home screen for full-screen PWA mode.

## Configuration

Buttons, grid dimensions, and application profiles are defined in `config.json` and validated with Pydantic v2 on load. Changes to `config.json` are hot-reloaded based on file `mtime`; if a save leaves invalid JSON on disk, the server logs a warning and keeps serving the last valid configuration.

```json
{
  "profiles": {
    "cursor": {
      "label": "CURSOR",
      "match_processes": ["cursor.exe", "code.exe"],
      "preferred_language": "en",
      "buttons": [
        {
          "id": "cmd_palette",
          "label": "Palette",
          "icon": "command",
          "color": "#38bdf8",
          "type": "hotkey",
          "payload": ["ctrl", "shift", "p"]
        }
      ]
    }
  }
}
```

## Security Model & Scope

Pocket Deck is built for **trusted local networks**:

- **Authentication & CSRF:** Generates a local pairing token stored in `.pocket_deck_token` (gitignored), checks HTTP/WebSocket tokens with `hmac.compare_digest`, and requires `X-PocketDeck-Client: 1` on mutating endpoints.
- **URL Allowlist:** `url` actions are restricted in both `models.py` and `actions.py` to `http`, `https`, and `ms-settings`.
- **Offline Frontend:** UI icons are vendored locally in `static/vendor/lucide.min.js` and button labels are rendered via `textContent`.
- **Transport Limitation:** The server speaks plaintext HTTP/WS on LAN by default so mobile browsers can connect without installing self-signed certificates. Do not expose port `8000` to the public internet; place it behind TLS (e.g., Tailscale or a reverse proxy) on untrusted networks.

See [SECURITY.md](SECURITY.md) for the full threat model and known limitations.

## Development & Quality Checks

```bash
pip install -e ".[dev]"
ruff format --check .
ruff check .
mypy --platform linux .
mypy --platform win32 .
pytest -vv --tb=short
```

## Contributing

Contributions are welcome. Please read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a pull request.

## License

MIT — see [LICENSE](LICENSE).
