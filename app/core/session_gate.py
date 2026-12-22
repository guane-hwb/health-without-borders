"""
Refuse a request without a session before its body is read.

FastAPI reads and parses the body before it resolves ``get_current_user``, so a
request without a token cost memory and CPU before its ``401``: a few bodies of
10 MB at a time were enough to run an instance out of memory (audit
be-22dic26-cuerpo-grande-sin-sesion-agota-memoria).

This only looks at what needs no database: that the bearer token is an access
token of ours and has not expired. ``get_current_user`` still decides whether it
was revoked and whether the account is active, and answers the same ``401``.
"""

import json
from typing import Awaitable, Callable, Dict, Optional

from jwt import PyJWTError

from app.core.config import settings
from app.core.security import decode_token

Scope = Dict
Message = Dict
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


def is_public(path: str) -> bool:
    """Whether a path may receive a body without an access token."""
    if not path.startswith(f"{settings.API_V1_STR}/"):
        return True
    # /logout answers for itself: it accepts an access token that has expired.
    return path.startswith(f"{settings.API_V1_STR}/login/") or path == f"{settings.API_V1_STR}/logout"


def refusal(authorization: str) -> Optional[str]:
    """Why a request with this Authorization header has no session, or None."""
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        return "Not authenticated"
    try:
        claims = decode_token(token)
    except PyJWTError:
        return "Could not validate credentials"
    if claims.get("type", "access") != "access":
        return "Could not validate credentials"
    return None


def _has_body(headers: Dict[bytes, bytes]) -> bool:
    return b"transfer-encoding" in headers or headers.get(b"content-length", b"0") != b"0"


class SessionGateMiddleware:
    """Answer 401 to a request with a body and no session, without reading it."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and not is_public(scope["path"]):
            headers = dict(scope["headers"])
            if _has_body(headers):
                detail = refusal(headers.get(b"authorization", b"").decode("latin-1"))
                if detail is not None:
                    await _reject(send, detail)
                    return
        await self.app(scope, receive, send)


async def _reject(send: Send, detail: str) -> None:
    body = json.dumps({"detail": detail}).encode()
    await send(
        {
            "type": "http.response.start",
            "status": 401,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"www-authenticate", b"Bearer"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
