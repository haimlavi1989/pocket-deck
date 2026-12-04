import hmac
import os
import secrets
import sys
from pathlib import Path

from fastapi import Header, HTTPException, WebSocket, status

BASE_DIR = Path(__file__).parent
TOKEN_FILE = BASE_DIR / ".pocket_deck_token"
CUSTOM_CLIENT_HEADER = "1"


def get_or_create_token() -> str:
    env_token = os.getenv("POCKET_DECK_TOKEN", "").strip()
    if env_token:
        return env_token

    if TOKEN_FILE.exists():
        stored = TOKEN_FILE.read_text(encoding="utf-8").strip()
        if len(stored) >= 24:
            return stored

    generated = secrets.token_urlsafe(32)
    TOKEN_FILE.write_text(generated, encoding="utf-8")
    return generated


def verify_token_value(candidate: str | None) -> bool:
    if not candidate:
        return False
    expected = get_or_create_token()
    return hmac.compare_digest(candidate.encode("utf-8"), expected.encode("utf-8"))


def _extract_bearer(authorization: str | None) -> str | None:
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


def require_auth(authorization: str | None = Header(default=None)) -> str:
    token = _extract_bearer(authorization)
    if not verify_token_value(token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing pairing token",
        )
    return token or ""


def require_csrf_and_auth(
    authorization: str | None = Header(default=None),
    x_pocketdeck_client: str | None = Header(default=None),
) -> str:
    token = require_auth(authorization)
    if x_pocketdeck_client != CUSTOM_CLIENT_HEADER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Missing anti-CSRF client header",
        )
    return token


async def authenticate_websocket(ws: WebSocket) -> bool:
    token = ws.query_params.get("token")
    if verify_token_value(token):
        return True
    await ws.close(code=status.WS_1008_POLICY_VIOLATION, reason="Unauthorized")
    return False


def print_pairing_banner(local_ip: str, port: int = 8000) -> None:
    if sys.stdout is None:
        return
    token = get_or_create_token()
    pairing_url = f"http://{local_ip}:{port}/?token={token}"
    print("\n============================================================")
    print("  POCKET DECK v3.0 — SECURE STUDIO CONSOLE")
    print(f"  Pairing URL : {pairing_url}")
    print(f"  Token File  : {TOKEN_FILE.name}")
    print("============================================================\n")
    try:
        import qrcode

        qr = qrcode.QRCode(border=1)
        qr.add_data(pairing_url)
        qr.make(fit=True)
        qr.print_ascii(invert=True)
        print()
    except Exception:
        pass