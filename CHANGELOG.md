# Changelog

All notable changes to Pocket Deck are documented in this file.

## [Unreleased]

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
