# Pocket Deck

Local-network macro deck and system controller that turns a smartphone or tablet into a low-latency touch console for a desktop workstation.

[![CI](https://github.com/haimlavi1989/pocket-deck/actions/workflows/ci.yml/badge.svg)](https://github.com/haimlavi1989/pocket-deck/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)
![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)

Pocket Deck pairs a mobile-first web/PWA interface (`src/pocket_deck/static/index.html`) with a Python FastAPI backend over REST and WebSockets. It synchronizes master volume, microphone mute state, active audio output, Windows media transport (SMTC), foreground app profiles, keyboard layout, and CPU/RAM telemetry in real time.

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
    CLI["CLI Entry Point<br/>pocket_deck/cli.py"]
    UI["Mobile / Tablet PWA<br/>pocket_deck/static/index.html + local Lucide"]
    API["FastAPI Server<br/>pocket_deck/server.py + security.py"]
    CFG["Config & User Paths<br/>pocket_deck/models.py + paths.py"]
    REG["CommandRegistry<br/>pocket_deck/registry.py"]
    ACT["Action Executor<br/>pocket_deck/actions.py"]
    SYS["System Controllers<br/>audio / media / language / monitor"]

    CLI --> API
    UI <-->|"REST + WebSocket (LAN)"| API
    API --> CFG
    API --> REG
    REG --> ACT
    API <-->|"0.6s poll & hardware commands"| SYS
```

### Package Layout (`src/pocket_deck/`)

- `cli.py` — `pocket-deck` CLI entry point (`--host`, `--port`, `--config`, `--token-file`).
- `server.py` — FastAPI routes, parallel WebSocket state broadcaster with per-client timeout, mtime-cached config loader, and background monitor loop.
- `security.py` — Pairing token persistence, `hmac.compare_digest` verification on UTF-8 bytes, anti-CSRF header guard, and bind-host-aware QR banner.
- `paths.py` — Persistent per-user runtime paths (`%APPDATA%\pocket-deck` for config and `%LOCALAPPDATA%\pocket-deck` for the machine-local token on Windows, `$XDG_CONFIG_HOME/pocket-deck` or `~/.config/pocket-deck` on Linux/macOS) with CLI/env overrides.
- `models.py` — Pydantic v2 schemas, URL scheme allowlisting (`http`, `https`, `ms-settings`), profile matching, and cyclic macro validation.
- `registry.py` — `CommandRegistry` routing built-in hardware commands and config-defined button actions.
- `actions.py` — OS-level execution for `hotkey`, `url`, `app`, `lock`, and `macro` actions.
- `audio_manager.py` — Windows Core Audio (`pycaw`) controller with scoped COM initialization.
- `media_manager.py` — Windows SMTC (`winrt`) session reader and transport controls.
- `language_manager.py` — Generic 64-bit HKL keyboard layout inspector and switcher.
- `context_monitor.py` — Foreground process detection and `psutil` system telemetry.
- `default_config.json` & `static/` — Packaged fallback configuration and offline PWA assets loaded via `importlib.resources`.

## Quick Start

1. Clone the repository and create a virtual environment:

```bash
git clone https://github.com/haimlavi1989/pocket-deck.git
cd pocket-deck
python -m venv .venv
```

2. Activate the virtual environment and install the package:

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

3. Start the server:

```bash
pocket-deck --host 0.0.0.0 --port 8000
```

4. Scan the terminal QR code from a phone or tablet on the same Wi-Fi network, then add the page to your home screen for full-screen PWA mode.

### CLI Options

| Flag | Default | Description |
| :--- | :--- | :--- |
| `--host` | `0.0.0.0` | Bind address (`127.0.0.1` for local-only use; banner and QR match the bind address) |
| `--port`, `-p` | `8000` | TCP port to listen on |
| `--config` | User data dir (`config.json`) | Custom path to a `config.json` file (also via `POCKET_DECK_CONFIG`) |
| `--token-file` | User data dir (`.pocket_deck_token`) | Custom path to store the pairing token (also via `POCKET_DECK_TOKEN_FILE`) |

## Configuration

By default, Pocket Deck looks for user runtime files in a persistent per-user directory (independent of your current working directory):

- **Windows:** `%APPDATA%\pocket-deck\config.json` and `%LOCALAPPDATA%\pocket-deck\.pocket_deck_token` (non-roaming)
- **Linux / macOS:** `$XDG_CONFIG_HOME/pocket-deck/` (defaults to `~/.config/pocket-deck/`)

If no user `config.json` exists yet, the server falls back to the bundled `default_config.json`. To create a customizable copy in your user config directory:

```bash
python -c "from importlib.resources import files; from pocket_deck.paths import resolve_config_path; p = resolve_config_path(); p.parent.mkdir(parents=True, exist_ok=True); p.write_text(files('pocket_deck').joinpath('default_config.json').read_text(encoding='utf-8'), encoding='utf-8'); print('Wrote', p)"
```

Or point directly to any file with `pocket-deck --config path/to/config.json`. Changes to `config.json` are hot-reloaded based on file `mtime`; if a save leaves invalid JSON on disk, the server logs a warning and keeps serving the last valid configuration.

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

- **Bind Address:** `pocket-deck` defaults to `--host 0.0.0.0` so a phone on the same Wi-Fi network can reach it out of the box. Use `--host 127.0.0.1` for local-only testing.
- **Authentication & CSRF:** Generates a local pairing token stored in the persistent user data directory, checks HTTP/WebSocket tokens with `hmac.compare_digest` over UTF-8 bytes, and requires `X-PocketDeck-Client: 1` on mutating endpoints.
- **URL Allowlist:** `url` actions are restricted in both `models.py` and `actions.py` to `http`, `https`, and `ms-settings`.
- **Offline Frontend:** UI icons are vendored locally in `src/pocket_deck/static/vendor/lucide.min.js` and button labels are rendered via `textContent`.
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
