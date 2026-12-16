# Pocket Deck

Local-network macro deck and system controller that turns a smartphone or tablet into a low-latency touch console for a desktop workstation.

[![CI](https://github.com/haimlavi1989/pocket-deck/actions/workflows/ci.yml/badge.svg)](https://github.com/haimlavi1989/pocket-deck/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)
![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)

Pocket Deck pairs a mobile-first web/PWA interface (`src/pocket_deck/static/index.html`) with a Python FastAPI backend over REST and WebSockets. It synchronizes master volume, microphone mute state, active audio output, Windows media transport (SMTC), foreground app profiles, keyboard layout, and CPU/RAM telemetry in real time.

![Pocket Deck v4.1 — Hardware Console](docs/assets/preview.png)

> *Note: The right-sidebar sound box includes a decorative 3-mode audio visualizer (`SKYLINE`, `WAVE`, `MATRIX`) driven by volume and playback state rather than real-time FFT spectrum analysis.*

## Platform Support

| Capability | Windows | macOS | Linux |
| :--- | :--- | :--- | :--- |
| Web UI, REST/WebSocket API, URLs, Hotkeys, App Launch | Full | Partial | Partial |
| Live CPU & RAM Telemetry (`psutil`) | Full | Full | Full |
| Two-Way Audio (volume, mic mute, output switch) | Full (`pycaw`) | Stub / Not yet supported | Full (PulseAudio / PipeWire via `pactl`) |
| Media Transport (play/pause, next, previous, now playing) | Full (`WinRT SMTC` + `SendInput`) | Stub / Not yet supported | Full (MPRIS over D-Bus via `jeepney`) |
| Foreground Auto-Profiles (active app and window title) | Full (`GetForegroundWindow`) | Stub / Not yet supported | X11 and XWayland apps (`_NET_ACTIVE_WINDOW`); native Wayland windows are not visible |
| Keyboard Layout Switcher (`GetKeyboardLayoutList` / 64-bit HKL) | Full | Stub / Not yet supported | Stub / Not yet supported |

### Linux and macOS status

The table above shows what each platform supports. On Linux, hotkeys, URLs, app launch, audio, media and auto-profiles work, and they are checked in CI against real PulseAudio, D-Bus and X servers. On macOS, hotkeys, URLs, app launch and lock work, and they are checked in CI only so far. Keys a platform cannot send return an error in the app instead of being dropped silently.

Not supported yet: macOS audio, media and foreground detection, and keyboard layout switching on Linux and macOS.

The bundled buttons and profiles have a key combination for each OS. A button that has none for the OS you run on, such as **Voice Type** outside Windows, shows an error in the app when you tap it.

### Running on Linux

Run `pocket-deck` from a terminal inside your desktop session, not over SSH, so it can reach the display, the audio server and the session bus.

- **X11 session for hotkeys and auto-profiles.** Hotkeys are sent through X11, and the foreground window is read from X11. On a Wayland desktop only XWayland apps receive keys and are detected, so pick the Xorg session at login (on Ubuntu: "Ubuntu on Xorg") if you rely on them.
- **tkinter for hotkeys.** `pyautogui` needs it. Install it with your system package manager, for example `sudo apt install python3-tk` or `sudo dnf install python3-tkinter`, matching the Python version you run.
- **`pactl` for audio**. It ships in the `pulseaudio-utils` package on Debian, Ubuntu and Fedora. It works with PulseAudio and with PipeWire through `pipewire-pulse`.
- **D-Bus session bus for media**. Every desktop session has one. The Python client, `jeepney`, is installed automatically on Linux.
- **X authority for auto-profiles**. Desktop sessions set `XAUTHORITY` or create `~/.Xauthority`. If the server log says foreground window detection is off, check that one of them exists.
- **Bundled buttons.** **Snap Left**, **Snap Right** and **Desktop** use the Super key, as GNOME and KDE do by default. **Screenshot** sends Print Screen, and the terminal profile switches tabs with Ctrl+Page Up and Ctrl+Page Down. **Voice Type** and the terminal's **Split** have no Linux shortcut.
- **Keyboard layout switching** is not supported on Linux yet.

### Running on macOS

macOS support is checked in CI only so far; it has not been tested on a real Mac yet. See [TESTING.md](TESTING.md#manual-macos-check) for the manual check.

- **Accessibility permission for hotkeys.** macOS drops synthetic key presses from apps it has not approved, without an error. Open **System Settings → Privacy & Security → Accessibility** and turn on the app that runs `pocket-deck` (Terminal, iTerm or your editor), then restart `pocket-deck`.
- **Key names.** In a plain key list, the code sends `ctrl` as `command` on macOS, so a `["ctrl", "t"]` button is meant to act as ⌘T. A per-OS map (see [Configuration](#configuration)) is sent exactly as written, so use it for a shortcut that really needs Control on a Mac, such as ⌃C in a terminal. Neither has been confirmed on a real Mac yet; the [manual macOS check](TESTING.md#manual-macos-check) covers both, so don't rely on them until someone has run it. pyautogui has no `win` or `playpause` key on macOS, so such keys return an error in the app instead of being dropped silently.
- **Bundled buttons.** **Screenshot** sends ⌃⇧⌘4 (an area to the clipboard), **Desktop** sends F11 (Show Desktop), and the browser, editor and terminal buttons use Mac shortcuts such as ⌥⌘I for developer tools and ⇧⌘] for the next terminal tab. **Voice Type**, **Snap Left** and **Snap Right** have no Mac shortcut. The browser, editor and terminal profiles already list Mac app names (Google Chrome, Safari, Terminal, iTerm2 and others), but they only switch on their own once macOS foreground detection exists.
- **App launch** uses `open -a <name>`, so set a `darwin` entry in an `app` action, for example `{"darwin": "Safari"}`.
- **Lock** puts the display to sleep (`pmset displaysleepnow`). It locks the Mac only if *Require password after screen saver begins or display is turned off* is set to *Immediately*.
- **Audio, media, auto-profiles and keyboard layout** are not supported on macOS yet; their controls show as unavailable.

## Architecture

```mermaid
flowchart LR
    CLI["CLI Entry Point<br/>pocket_deck/cli.py"]
    UI["Mobile / Tablet PWA<br/>pocket_deck/static/index.html + local Lucide"]
    API["FastAPI App Factory<br/>create_app() + TokenManager"]
    CFG["Config & User Paths<br/>pocket_deck/models.py + paths.py"]
    REG["CommandRegistry<br/>pocket_deck/registry.py"]
    ACT["Action Executor<br/>pocket_deck/actions.py"]
    SYS["Platform Backends<br/>Protocol + Windows* / Null*"]

    CLI --> API
    UI <-->|"REST + WebSocket (LAN)"| API
    API --> CFG
    API --> REG
    REG --> ACT
    API <-->|"0.6s poll & hardware commands"| SYS
```

### Package Layout (`src/pocket_deck/`)

- `cli.py` — `pocket-deck` CLI entry point (`--host`, `--port`, `--config`, `--token-file`, `--log-level`, and `init-config`) and logging setup.
- `server.py` — `create_app()` factory, frozen `AppSettings`, and `AppRuntime` container with injected backends, typed WebSocket `StateEnvelope` broadcasting, mtime-cached config reloading, and background monitor loop.
- `security.py` — `TokenManager` for pairing token persistence, `hmac.compare_digest` verification on UTF-8 bytes, anti-CSRF header guard, and bind-host-aware QR banner.
- `paths.py` — Persistent per-user runtime paths (`%APPDATA%\pocket-deck` for config and `%LOCALAPPDATA%\pocket-deck` for the machine-local token on Windows, `$XDG_CONFIG_HOME/pocket-deck` or `~/.config/pocket-deck` on Linux/macOS).
- `models.py` — Pydantic v2 config & runtime state schemas (`DeckConfig`, `SystemState`, `StateEnvelope`), URL scheme allowlisting (`http`, `https`, `ms-settings`), profile matching, and cyclic macro validation.
- `registry.py` — `CommandRegistry` routing built-in hardware commands and config-defined button actions.
- `actions.py` — OS-level execution for `hotkey`, `url`, `app`, `lock`, and `macro` actions.
- `backends/` — Platform abstraction (`protocols.py`) with `Windows*` implementations (`windows/` package: `audio.py`, `language.py`, `media.py`, `monitor.py`), Linux backends in `linux/` (`audio.py` drives `pactl` when it is on `PATH`, `media.py` talks MPRIS over D-Bus, `monitor.py` reads the X11 foreground window), and honest `Null*` implementations (`null.py`) for everything else. See [docs/DESIGN.md](docs/DESIGN.md) for architecture decision records (ADRs).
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
| `--log-level` | `info` | Uvicorn/application log level (`debug`, `info`, `warning`, `error`) |
| `--expose-docs` | `false` | Expose FastAPI `/docs` and `/redoc` endpoints (relaxes CSP only on those routes) |

## Configuration

By default, Pocket Deck looks for user runtime files in a persistent per-user directory (independent of your current working directory):

- **Windows:** `%APPDATA%\pocket-deck\config.json` and `%LOCALAPPDATA%\pocket-deck\.pocket_deck_token` (non-roaming)
- **Linux / macOS:** `$XDG_CONFIG_HOME/pocket-deck/` (defaults to `~/.config/pocket-deck/`)

If no user `config.json` exists yet, the server falls back to the bundled `default_config.json`. To create a customizable copy in your user config directory:

```bash
pocket-deck init-config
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
          "payload": ["ctrl", "shift", "p"],
          "hold_label": "Settings",
          "hold_type": "hotkey",
          "hold_payload": ["ctrl", ","]
        }
      ]
    }
  }
}
```

A `hotkey` payload is either a plain key list, as above, or a map with one key list per OS (`windows`, `darwin`, `linux`). A plain list is sent on every OS, with `ctrl` sent as `command` on macOS. A map is sent exactly as written for the current OS, and an OS left out of the map makes the button show an error there instead of sending something else:

```json
{
  "id": "term_interrupt",
  "label": "Interrupt",
  "type": "hotkey",
  "payload": {
    "windows": ["ctrl", "c"],
    "darwin": ["ctrl", "c"],
    "linux": ["ctrl", "c"]
  }
}
```

If you created a `config.json` with `pocket-deck init-config` before this change, it keeps the old Windows-only keys. To get the new defaults, run `pocket-deck init-config --force`, which overwrites your changes, or copy the buttons you want from `default_config.json`.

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
mypy --platform darwin .
pytest -vv --tb=short
```

See [TESTING.md](TESTING.md) for what CI proves on each operating system, what it cannot prove, and a manual check for macOS.

## Contributing

Contributions are welcome. Please read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a pull request.

## License

MIT — see [LICENSE](LICENSE).
