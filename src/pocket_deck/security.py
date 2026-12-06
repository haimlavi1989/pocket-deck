import hmac
import logging
import os
import re
import secrets
import sys
from pathlib import Path

from fastapi import Header, HTTPException, Request, WebSocket, status

from pocket_deck import __version__
from pocket_deck.paths import ensure_dir, resolve_token_file

logger = logging.getLogger(__name__)

CUSTOM_CLIENT_HEADER = "1"
WS_SUBPROTOCOL_NAME = "pocket-deck"
WS_TOKEN_SUBPROTOCOL_PREFIX = "pocket-deck.token."
MIN_TOKEN_LENGTH = 24
# Must stay in sync with isValidWsSubprotocolToken() in src/pocket_deck/static/app.js
TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9._~-]+$")
WILDCARD_HOSTS = frozenset({"", "0.0.0.0", "::"})


def _write_token_file(path: Path, token: str) -> None:
    ensure_dir(path.parent, private=True)
    if os.name == "nt":
        path.write_text(token, encoding="utf-8")
        return
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    fd = os.open(path, flags, 0o600)
    try:
        handle = os.fdopen(fd, "w", encoding="utf-8")
    except Exception:
        os.close(fd)
        raise
    with handle:
        handle.write(token)
    os.chmod(path, 0o600)


def resolve_pairing_host(bind_host: str, lan_ip: str) -> str:
    normalized = bind_host.strip()
    if normalized in WILDCARD_HOSTS:
        return lan_ip
    if ":" in normalized and not normalized.startswith("["):
        return f"[{normalized}]"
    return normalized


class TokenManager:
    """Manages pairing token persistence and HTTP/WebSocket authentication."""

    def __init__(self, token_file: Path | None = None) -> None:
        self.token_file = token_file if token_file is not None else resolve_token_file()
        self._cached_token: str | None = None

    def get_or_create_token(self) -> str:
        env_token = os.getenv("POCKET_DECK_TOKEN", "").strip()
        if env_token:
            if len(env_token) < MIN_TOKEN_LENGTH:
                raise ValueError(
                    f"POCKET_DECK_TOKEN must be at least {MIN_TOKEN_LENGTH} characters long"
                )
            if not TOKEN_PATTERN.fullmatch(env_token):
                raise ValueError(
                    "POCKET_DECK_TOKEN must contain only URL/WebSocket-safe characters "
                    "(A-Z, a-z, 0-9, ., _, ~, -)"
                )
            return env_token
        if self._cached_token is not None:
            return self._cached_token
        if self.token_file.exists():
            stored = self.token_file.read_text(encoding="utf-8").strip()
            if len(stored) >= MIN_TOKEN_LENGTH and TOKEN_PATTERN.fullmatch(stored):
                self._cached_token = stored
                return stored
            logger.warning(
                "Stored token in %s is invalid or shorter than %d chars; regenerating",
                self.token_file,
                MIN_TOKEN_LENGTH,
            )
        token = secrets.token_urlsafe(32)
        _write_token_file(self.token_file, token)
        self._cached_token = token
        return token

    def verify_token(self, candidate: str) -> bool:
        expected = self.get_or_create_token()
        if len(candidate) < MIN_TOKEN_LENGTH:
            return False
        return hmac.compare_digest(candidate.encode("utf-8"), expected.encode("utf-8"))

    def require_auth(
        self,
        request: Request,
        authorization: str | None = Header(default=None),
    ) -> None:
        client_host = request.client.host if request.client else "unknown"
        if not authorization or not authorization.startswith("Bearer "):
            logger.warning(
                "Rejected HTTP request from %s: missing or malformed Authorization header",
                client_host,
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Missing or invalid Bearer token",
            )
        token = authorization.removeprefix("Bearer ").strip()
        if not self.verify_token(token):
            logger.warning(
                "Rejected HTTP request from %s: invalid authentication token",
                client_host,
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid authentication token",
            )

    def require_csrf_and_auth(
        self,
        request: Request,
        authorization: str | None = Header(default=None),
        x_pocketdeck_client: str | None = Header(default=None),
    ) -> None:
        self.require_auth(request, authorization)
        if x_pocketdeck_client != CUSTOM_CLIENT_HEADER:
            client_host = request.client.host if request.client else "unknown"
            logger.warning(
                "Rejected mutating request from %s: missing or invalid anti-CSRF header",
                client_host,
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Missing required anti-CSRF client header",
            )

    @staticmethod
    def _offered_ws_protocols(ws: WebSocket) -> list[str]:
        raw = ws.headers.get("sec-websocket-protocol", "")
        return [item.strip() for item in raw.split(",") if item.strip()]

    def negotiate_ws_subprotocol(self, ws: WebSocket) -> str | None:
        offered = self._offered_ws_protocols(ws)
        if WS_SUBPROTOCOL_NAME in offered:
            return WS_SUBPROTOCOL_NAME
        return None

    def _extract_ws_token(self, ws: WebSocket) -> str:
        for proto in self._offered_ws_protocols(ws):
            if proto.startswith(WS_TOKEN_SUBPROTOCOL_PREFIX):
                return proto[len(WS_TOKEN_SUBPROTOCOL_PREFIX) :]
        return ws.query_params.get("token", "")

    async def authenticate_websocket(self, ws: WebSocket) -> bool:
        token = self._extract_ws_token(ws)
        if not self.verify_token(token):
            client_host = ws.client.host if ws.client else "unknown"
            logger.warning("Rejected WebSocket connection from %s: invalid token", client_host)
            await ws.close(code=status.WS_1008_POLICY_VIOLATION)
            return False
        return True

    def print_pairing_banner(
        self, display_host: str, port: int = 8000, version: str = __version__
    ) -> None:
        token = self.get_or_create_token()
        if sys.stdout is None:
            return
        pairing_url = f"http://{display_host}:{port}/?token={token}"
        print("\n============================================================")
        print(f"  POCKET DECK v{version} — LOCAL STUDIO CONSOLE")
        print(f"  Pairing URL : {pairing_url}")
        print(f"  Token File  : {self.token_file}")
        print("============================================================\n")
        try:
            import qrcode

            qr = qrcode.QRCode(border=1)
            qr.add_data(pairing_url)
            qr.make(fit=True)
            qr.print_ascii(invert=True)
            print()
        except Exception:
            logger.debug("Could not render ASCII QR code in terminal", exc_info=True)


_TOKEN_QUERY_RE = re.compile(r"([?&]token=)[^&\s\x22\x27]+", re.IGNORECASE)


def _redact_token_value(value: object) -> object:
    if isinstance(value, str):
        return _TOKEN_QUERY_RE.sub(r"\1[REDACTED]", value)
    return value


class TokenRedactionFilter(logging.Filter):
    """Redact ?token= / &token= query parameters from access log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = _TOKEN_QUERY_RE.sub(r"\1[REDACTED]", record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(_redact_token_value(arg) for arg in record.args)
        elif isinstance(record.args, dict):
            record.args = {k: _redact_token_value(v) for k, v in record.args.items()}
        return True


def install_uvicorn_token_redaction() -> None:
    """Attach TokenRedactionFilter once to uvicorn.access and uvicorn.error loggers."""
    for logger_name in ("uvicorn.access", "uvicorn.error"):
        target_logger = logging.getLogger(logger_name)
        if not any(isinstance(f, TokenRedactionFilter) for f in target_logger.filters):
            target_logger.addFilter(TokenRedactionFilter())
