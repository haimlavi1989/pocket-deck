# Architecture & Design Decisions (ADRs)

This document records the core engineering trade-offs behind Pocket Deck.

## ADR-01: Trusted-LAN Plaintext HTTP/WS with Token & Subprotocol Auth
- **Context:** Mobile browsers reject self-signed TLS certificates unless a custom CA is manually installed on the device, which creates high onboarding friction for a local macro deck.
- **Decision:** Serve plaintext HTTP/WS on the LAN by default, protected by a 24+ character pairing token (`hmac.compare_digest`), anti-CSRF header (`X-PocketDeck-Client: 1`) on mutating routes, and WebSocket `Sec-WebSocket-Protocol` authentication so tokens stay out of URLs and logs.
- **Consequences:** Zero-friction QR onboarding on private Wi-Fi; users on untrusted networks must front the server with TLS (e.g., Tailscale or a reverse proxy).

## ADR-02: Platform Backend Protocols & `asyncio.to_thread` COM Isolation
- **Context:** Windows audio (`pycaw`), media transport (`WinRT SMTC` / `SendInput`), and window/keyboard APIs rely on synchronous COM and Win32 calls that would block FastAPI's asyncio event loop and fail to import on Linux/macOS.
- **Decision:** Define typed `Protocol` interfaces (`backends/protocols.py`) with `Windows*` implementations under `backends/windows/` and honest `Null*` implementations (`backends/null.py`) for non-Windows hosts. Offload blocking COM/Win32 calls via `asyncio.to_thread` inside explicit COM scopes.
- **Consequences:** Full CI coverage and graceful degradation on Linux/macOS without breaking the event loop on Windows.

## ADR-03: Zero-Build Offline PWA & Decorative Canvas Visualizer
- **Context:** Keeping `pocket-deck` installable as a single Python package (`pip install`) without a Node.js build pipeline simplifies maintenance and offline LAN reliability.
- **Decision:** Ship vanilla HTML/CSS/JS with locally vendored Lucide icons (`static/vendor/lucide.min.js`) under a strict CSP (`script-src 'self'`, no `'unsafe-inline'`). Render the right-sidebar visualizer as a lightweight decorative Canvas animation (`SKYLINE`, `WAVE`, `MATRIX`, `OFF`) capped at 30 FPS and driven by volume/playback state rather than FFT audio capture.
- **Consequences:** Fast cold starts, zero external CDN dependencies, and predictable mobile CPU usage.

## ADR-04: Win32 `SendInput` x64 Struct Layout & `pycaw` Peak Fallback
- **Context:** Some media players (or browser tabs) do not register a Windows SMTC session, causing `SMTC` state queries to report idle and media-key toggles to no-op.
- **Decision:** Fall back to `pycaw` `IAudioMeterInformation.GetPeakValue()` to detect active playback when SMTC has no session, and dispatch hardware media virtual keys via Win32 `SendInput` using a 40-byte x64 `_INPUT` union (including `_MOUSEINPUT`) with return-value logging.
- **Consequences:** Reliable Play/Pause control and playback state detection even for apps outside SMTC.
