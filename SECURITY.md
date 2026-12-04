# Security Policy & Threat Model

Pocket Deck executes OS-level hotkeys, launches local applications, and controls system audio over a local network (LAN). Because local network listeners are attractive targets for lateral movement and browser-based Cross-Site Request Forgery (CSRF), Pocket Deck enforces defense-in-depth controls by default.

## Threat Model & Mitigations

| Threat Vector | Mitigation Implemented |
| :--- | :--- |
| **Unauthorized LAN Access** | On first startup, the server generates a 256-bit cryptographically random pairing token (`secrets.token_urlsafe(32)`) persisted to `.pocket_deck_token` (git-ignored). Every HTTP API call and WebSocket handshake requires this token, verified via constant-time comparison (`hmac.compare_digest`). |
| **Browser-Based CSRF** | Malicious websites opened on the host machine cannot trigger local actions via simple cross-origin requests. All state-mutating `POST` endpoints require both a `Bearer` token and the custom `X-PocketDeck-Client: 1` header, forcing CORS preflight enforcement. |
| **Unauthenticated WebSockets** | Connections to `/ws` are authenticated prior to `ws.accept()`. Missing or invalid tokens are immediately rejected with WebSocket close code `1008` (Policy Violation). |
| **Token Leakage in Browser History** | QR pairing URLs (`/?token=...`) are ingested into `localStorage` on initial load and stripped immediately from the address bar via `window.history.replaceState`. |
| **Malformed or Cyclic Configs** | `config.json` is validated at startup and before execution using strict Pydantic v2 schemas (`models.py`), rejecting invalid action shapes and cyclic macro graphs (`A -> B -> A`). |

## Operational Recommendations

1. **Trusted Networks Only:** Run Pocket Deck only on trusted home or private local networks. Do not expose port `8000` directly to the public internet without TLS termination (e.g., Tailscale or a reverse proxy with HTTPS).
2. **Token Rotation:** To revoke a paired device at any time, delete `.pocket_deck_token` and restart the server to generate a new secret and QR code.

## Reporting a Vulnerability

If you discover a security vulnerability, please do **not** open a public issue. Open a private GitHub Security Advisory in this repository with reproduction steps and impact details.