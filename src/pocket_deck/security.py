import hmac
import logging
import os
import secrets
import sys
from pathlib import Path

from fastapi import Header, HTTPException, Request, WebSocket, status

from pocket_deck import __version__
from pocket_deck.paths import ensure_dir, resolve_token_file

logger = logging.getLogger(__name__)

TOKEN_FILE = resolve_token_file()
CUSTOM_CLIENT_HEADER = "1"
MIN_TOKEN_LENGTH = 24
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


def get_or_create_token() -> str:
    env_token = os.getenv("POCKET_DECK_TOKEN", "").strip()
    if env_token:
        if len(env_token) < MIN_TOKEN_LENGTH:
            raise ValueError(
                f"POCKET_DECK_TOKEN must be at least {MIN_TOKEN_LENGTH} characters long"
            )
        return env_token
    if TOKEN_FILE.exists():
        stored = TOKEN_FILE.read_text(encoding="utf-8").strip()
        if len(stored) >= MIN_TOKEN_LENGTH:
            return stored
        logger.warning(
            "Stored token in %s is shorter than %d characters; regenerating",
            TOKEN_FILE,
            MIN_TOKEN_LENGTH,
        )
    token = secrets.token_urlsafe(32)
    _write_token_file(TOKEN_FILE, token)
    return token


def verify_token(candidate: str) -> bool:
    expected = get_or_create_token()
    if len(candidate) < MIN_TOKEN_LENGTH:
        return False
    return hmac.compare_digest(candidate.encode("utf-8"), expected.encode("utf-8"))


def require_auth(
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
    if not verify_token(token):
        logger.warning(
            "Rejected HTTP request from %s: invalid authentication token",
            client_host,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token",
        )


def require_csrf_and_auth(
    request: Request,
    authorization: str | None = Header(default=None),
    x_pocketdeck_client: str | None = Header(default=None),
) -> None:
    require_auth(request, authorization)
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


async def authenticate_websocket(ws: WebSocket) -> bool:
    token = ws.query_params.get("token", "")
    if not verify_token(token):
        client_host = ws.client.host if ws.client else "unknown"
        logger.warning("Rejected WebSocket connection from %s: invalid token", client_host)
        await ws.close(code=status.WS_1008_POLICY_VIOLATION)
        return False
    return True


def detect_listen_host(default: str = "0.0.0.0") -> str:
    env_host = os.getenv("POCKET_DECK_HOST", "").strip()
    if env_host:
        return env_host
    for idx, arg in enumerate(sys.argv):
        if arg == "--host" and idx + 1 < len(sys.argv):
            return sys.argv[idx + 1].strip()
        if arg.startswith("--host="):
            return arg.split("=", 1)[1].strip()
    return default


def resolve_pairing_host(bind_host: str, lan_ip: str) -> str:
    normalized = bind_host.strip()
    if normalized in WILDCARD_HOSTS:
        return lan_ip
    if ":" in normalized and not normalized.startswith("["):
        return f"[{normalized}]"
    return normalized


def detect_listen_port(default: int = 8000) -> int:
    env_port = os.getenv("POCKET_DECK_PORT", "").strip()
    if env_port.isdigit():
        return int(env_port)
    for idx, arg in enumerate(sys.argv):
        if arg in {"--port", "-p"} and idx + 1 < len(sys.argv):
            next_arg = sys.argv[idx + 1]
            if next_arg.isdigit():
                return int(next_arg)
        if arg.startswith("--port="):
            raw = arg.split("=", 1)[1]
            if raw.isdigit():
                return int(raw)
    return default


def print_pairing_banner(display_host: str, port: int = 8000, version: str = __version__) -> None:
    token = get_or_create_token()
    if sys.stdout is None:
        return
    pairing_url = f"http://{display_host}:{port}/?token={token}"
    print("\n============================================================")
    print(f"  POCKET DECK v{version} — LOCAL STUDIO CONSOLE")
    print(f"  Pairing URL : {pairing_url}")
    print(f"  Token File  : {TOKEN_FILE}")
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
