"""Token check shared by the AI-facing endpoints: MCP (/mcp) and the A2A agents (/a2a/...).

Both accept the same personal access tokens (app/tokens.py), sent as
`Authorization: Bearer mem_...`.
"""
import uuid

import anyio.to_thread
from starlette.types import ASGIApp, Receive, Scope, Send

from app.db import SessionLocal
from app.tokens import user_for_token

# Where TokenAuth leaves the token owner's id for the code behind it (in the ASGI scope).
USER_KEY = "memoory_user_id"


def _lookup(token: str) -> uuid.UUID | None:
    """Token -> user id (database call; run in a worker thread)."""
    with SessionLocal() as db:
        return user_for_token(db, token)


def bearer_token(scope: Scope) -> str:
    """The token from `Authorization: Bearer <token>`, or "" if there isn't one."""
    header = dict(scope.get("headers", [])).get(b"authorization", b"").decode("latin-1")
    scheme, _, token = header.partition(" ")
    return token.strip() if scheme.lower() == "bearer" else ""


class TokenAuth:
    """ASGI wrapper: 401 unless the request carries a valid personal access token.

    On success it puts the user id in the request scope (`USER_KEY`), where the
    MCP tools and the A2A agents read it. Every query then filters by that id.
    """

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Check the token, then hand the request on."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        token = bearer_token(scope)
        user_id = await anyio.to_thread.run_sync(_lookup, token) if token else None
        if user_id is None:
            await send({"type": "http.response.start", "status": 401, "headers": [
                (b"content-type", b"application/json"),
                (b"www-authenticate", b'Bearer realm="memoory"'),
            ]})
            await send({"type": "http.response.body",
                        "body": b'{"detail":"Send a Memoory access token: Authorization: Bearer mem_..."}'})
            return
        scope[USER_KEY] = user_id
        await self.app(scope, receive, send)
