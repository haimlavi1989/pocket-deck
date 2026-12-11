# Security Policy

## Supported Versions

Only the latest major release line (`4.x`) receives active security updates.

## Reporting a Vulnerability

Please do not open public GitHub issues for security vulnerabilities. Report issues privately via GitHub Security Advisories on the repository or by contacting the maintainer directly with:

- Affected version and operating system
- Reproduction steps or proof of concept
- Expected versus actual security impact

## Security Architecture & Hardening

- **Pairing token & authentication:** Pocket Deck enforces a minimum token length of 24 characters using URL/WebSocket-safe characters (`A-Z`, `a-z`, `0-9`, `.`, `_`, `~`, `-`), stored with restricted permissions (`0600` on POSIX) or supplied via `POCKET_DECK_TOKEN`. API requests require Bearer token authentication (`hmac.compare_digest`), and mutating endpoints require the anti-CSRF header `X-PocketDeck-Client: 1`.
- **WebSocket subprotocol authentication:** Browser clients authenticate `/ws` via `Sec-WebSocket-Protocol` (`pocket-deck`, `pocket-deck.token.<token>`) rather than placing the token in the WebSocket URL query string. Legacy `?token=` query authentication remains supported on the server for backwards compatibility.
- **Log token redaction:** `TokenRedactionFilter` is attached to both `uvicorn.access` and `uvicorn.error` during CLI logging initialization to redact `token=...` query parameters across log messages and arguments.
- **HTTP headers & strict Content Security Policy:** Responses set `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `X-Frame-Options: DENY`, `Permissions-Policy`, `Cache-Control: no-store` on `/api/*` routes, and a strict `Content-Security-Policy` (`default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'`) without `'unsafe-inline'` (bypassed only for `/docs` and `/redoc` when `--expose-docs` is enabled).

## Threat Model & Known Limitations

### Trust Boundary
Pocket Deck is designed for a **trusted local network (LAN)** where the host workstation and the controlling phone/tablet share a private Wi-Fi segment.

### In-Scope Mitigations
- **Unauthorized LAN clients:** Blocked by the 24+ character pairing token (`hmac.compare_digest` over UTF-8 bytes) on both HTTP and WebSocket endpoints.
- **Cross-Site Request Forgery (CSRF):** Mutating `/api/*` endpoints require `X-PocketDeck-Client: 1`, preventing simple cross-origin form/fetch submissions from malicious browser tabs.
- **XSS & clickjacking:** Strict CSP without `'unsafe-inline'`, `X-Frame-Options: DENY`, local vendored Lucide icons, and `textContent` rendering for user-configured labels.
- **Unsafe URL schemes:** `url` actions are allowlisted in both `models.py` and `actions.py` to `http`, `https`, and `ms-settings`.
- **Credential leakage in logs:** `TokenRedactionFilter` scrubs `token=...` query strings from Uvicorn access and error logs.

### Out of Scope / Known Limitations
- **Plaintext transport on LAN:** HTTP/WS is used by default so mobile browsers can connect without installing self-signed CA certificates. Do not expose port `8000` to the public internet; place it behind TLS (e.g., Tailscale or a reverse proxy) on untrusted networks.
- **Arbitrary host actions by design:** Any client holding the pairing token can trigger configured hotkeys, apps, URLs, and system audio/media controls. Treat the pairing token with the same sensitivity as an unlocked desktop session.
