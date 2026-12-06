# Security Policy

## Supported Versions

Only the latest major release line (`4.x`) receives active security updates.

## Reporting a Vulnerability

Please do not open public GitHub issues for security vulnerabilities. Report issues privately via GitHub Security Advisories on the repository or by contacting the maintainer directly with:

- Affected version and operating system
- Reproduction steps or proof of concept
- Expected versus actual security impact

## Security Architecture & Hardening

- **Pairing token & authentication:** Pocket Deck enforces a minimum token length of 24 characters using URL/WebSocket-safe characters (`A-Z`, `a-z`, `0-9`, `.`, `_`, `~`, `-`), stored with restricted permissions (`0600` on POSIX) or supplied via `POCKET_DECK_TOKEN`. API requests require authentication and CSRF protection (`X-Pocket-Deck-Client` and Bearer token verification).
- **WebSocket subprotocol authentication:** Browser clients authenticate `/ws` via `Sec-WebSocket-Protocol` (`pocket-deck`, `pocket-deck.token.<token>`) rather than placing the token in the WebSocket URL query string. Legacy `?token=` query authentication remains supported on the server for backwards compatibility.
- **Log token redaction:** `TokenRedactionFilter` is attached to both `uvicorn.access` and `uvicorn.error` during CLI logging initialization to redact `token=...` query parameters across log messages and arguments.
- **HTTP headers & strict Content Security Policy:** Responses set `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `X-Frame-Options: DENY`, `Permissions-Policy`, `Cache-Control: no-store` on `/api/*` routes, and a strict `Content-Security-Policy` (`default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'`) without `'unsafe-inline'` (bypassed only for `/docs` and `/redoc` when `--expose-docs` is enabled).
