# Changelog

All notable changes to Pocket Deck are documented in this file.

## [Unreleased]

### Added
- `hotkey` payloads can be a map with one key list per OS (`windows`, `darwin`, `linux`). A map is sent exactly as written for the current OS, so a macOS shortcut that needs Control (⌃C in a terminal, ⌃Tab in a browser) is no longer turned into Command; an OS left out of the map returns a 501 "unsupported" error. Plain key lists work as before.
- The bundled buttons and profiles now have macOS and Linux key combinations instead of Windows keys everywhere: for example Screenshot sends ⌃⇧⌘4 on macOS and Print Screen on Linux, Desktop sends F11 on macOS and Super+D on Linux, and terminal tab switching uses ⇧⌘[ / ⇧⌘] on macOS and Ctrl+Page Up / Page Down on Linux. Voice Type stays Windows only. The profiles also match macOS app names (Google Chrome, Safari, Brave Browser, Microsoft Edge, Terminal, iTerm2) and more Linux apps (Chromium, VSCodium, GNOME Terminal, Konsole, kitty and others). A `config.json` written earlier by `pocket-deck init-config` keeps its old keys. The macOS shortcuts have not been tried on a real Mac yet.
- Linux foreground window detection (`X11ContextMonitor`) for auto-profiles. It reads the active window's title and process from the X server, works on X11 sessions and for XWayland apps, and uses `python3-xlib`, which pyautogui already pulls in on Linux and is now declared directly. Without a reachable X display it stays off as before.
- Linux audio backend (`PulseAudioBackend`) that drives master volume, mute, microphone mute and output switching through `pactl`, so it works with PulseAudio and with PipeWire's `pipewire-pulse`. It is used automatically when `pactl` is installed; without a reachable audio server the controls stay marked unsupported. Volume steps are one relative change, capped at 100%. A CI job runs it against a real PulseAudio server with virtual devices.
- Linux media backend (`MprisMediaBackend`) that reads the playing track and sends play/pause, next and previous to desktop players and browsers over MPRIS on the D-Bus session bus. It prefers a playing player, then a paused one. Adds `jeepney` as a Linux-only dependency.

### Changed
- Profile matching ignores a trailing `.exe` on process names, so the bundled profiles (`chrome.exe`, `firefox.exe`, `code.exe` and the rest) also match the same apps on Linux, where the process is named `chrome`, `firefox` or `code`.
- CI now also runs the quality gates, test suite and packaging smoke test on `macos-latest`, so macOS regressions surface in pull requests.

### Fixed
- Hotkeys on Linux and macOS now return a clear 501 "unsupported" error instead of failing silently: key names the platform cannot send (for example `win` on macOS or `volumeup` on X11) are rejected rather than dropped, and a missing X11 display or tkinter no longer raises `SystemExit`, which could stop the server. Windows behaviour is unchanged.

### Documentation
- README sections on running Pocket Deck on Linux and macOS (requirements, the macOS Accessibility permission, and what is not supported yet), and a new `TESTING.md` that lists what CI proves on each OS, what it cannot prove, and a manual macOS check.

## [4.1.0] - 2026-12-11

### Added
- Decorative 3-mode audio visualizer (`SKYLINE`, `WAVE`, `MATRIX`, plus `OFF`) driven by volume and playback state (synthetic animation, capped at 30 FPS) alongside a quieter right-sidebar hierarchy.
- Windows `pycaw` audio peak fallback (offloaded via `asyncio.to_thread`) to detect active system playback when Windows SMTC has no session or fails to register.

### Fixed
- Fixed Win32 `_INPUT` struct size on 64-bit Windows (40 bytes via `_MOUSEINPUT` union member) so `SendInput` media keys dispatch reliably, with return-value logging and non-blocking thread offload.
- Unlocked the Play/Pause control when `mediaSupported` is `true` even without an active SMTC session.

## [4.0.1] - 2026-12-07

### Fixed
- **Screen Wake Lock:** Restored mobile keep-awake functionality using `navigator.wakeLock` (with automatic re-acquisition on `visibilitychange` and `release`) and a single-instance media fallback for plain `http://` LAN connections.

## [4.0.0] - 2026-12-07

### Added
- Redesigned web UI into the Tactile Pro Console (3-4-3 Bento keycap deck, OLED crossfade profile switching, full-width vertical volume fader with Fine-Scrub, zero-scroll mobile landscape layout, and server-backed Tap/Hold keycap actions).
- Packaged application under `pocket_deck` with a `pocket-deck` CLI entry point (`init-config` subcommand, `--host`, `--port`, `--config`, `--token-file`, `--log-level`, `--expose-docs`).
- Native `<dialog>` pairing modal (`#auth-modal`) with focus management, `Esc` dismissal, and keyboard shortcut isolation while open.
- Keyboard navigation on the volume fader (`ArrowUp`/`ArrowDown`/`ArrowLeft`/`ArrowRight`, `Home`, `End`, `PageUp`, `PageDown`) and guards when audio control is unsupported on the host platform.
- End-to-end tests running a live `uvicorn` server with `websockets` alongside unit and integration tests for security headers, CSP, subprotocol auth, CLI validation, and log redaction.

### Changed
- **Breaking default config migration:** Streamlined `default_config.json` from 20 to 10 buttons (3-4-3 Bento layout with Tap/Hold pairs) and removed `media_next`, `media_prev`, `win_settings`, `display_settings`, `emoji_picker`, and `new_desktop` from the default profile. Existing user configs with custom buttons remain supported, though unknown top-level or button keys now fail validation (`extra="forbid"`).
- **Security & transport hardening:** Redacted `token` query parameters on `uvicorn.access` and `uvicorn.error` loggers, authenticated WebSockets via `Sec-WebSocket-Protocol` with startup token character validation (clean CLI exit code `2` on invalid `POCKET_DECK_TOKEN`), tightened `Content-Security-Policy` (`connect-src 'self'`, no `'unsafe-inline'`), and added `Permissions-Policy` and `Cache-Control: no-store` on `/api/*`.
- **Volume fader & UI polish:** Switched volume updates to a single-flight trailing throttle (`100ms`) with deduplication, removed inline `onclick=` and `style=` attributes from `index.html`, neutralized active accent borders on unsupported controls, and added WebSocket exponential reconnect backoff (`1s` -> `15s`) and `prefers-reduced-motion` support.

### Migration Notes (v3.x -> v4.0.0)
- **Module imports:** Python modules now live under `pocket_deck` (for example `pocket_deck.cli`, `pocket_deck.server`, `pocket_deck.security`, and `pocket_deck.paths`). Update any scripts or tests importing legacy top-level modules.
- **Config & token file paths:** Configuration (`config.json`) and pairing token files now resolve via `pocket_deck.paths` (`resolve_config_path()` / `resolve_token_file()`) and can be overridden explicitly via `--config` / `--token-file` or `POCKET_DECK_TOKEN` (minimum 24 characters matching `[A-Za-z0-9._~-]+`).
