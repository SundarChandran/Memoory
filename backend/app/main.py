"""Memoory API entry point."""
import logging
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.routing import Route

from app.agents import advisor, bill_reader
from app.agents.common import mount_agent
from app.api import ask, auth, documents, health, notifications, products, tokens
from app.config import settings
from app.embeddings import warm_up
from app.mcp_server import mcp_asgi, mcp_running
from app.storage import ensure_bucket, get_s3

log = logging.getLogger("memoory")


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Run once when the API starts (before `yield`) and stops (after).

    On start we make sure the storage bucket exists. If storage is down we
    only log a warning, so the API still starts and /health/ready reports it.
    The embedding model loads in a background thread, so startup isn't slowed.
    """
    try:
        ensure_bucket(get_s3())
    except Exception as exc:  # noqa: BLE001 - don't block startup; /health/ready reports it
        log.warning("Storage not ready at startup: %s", exc)
    if settings.embedding_warmup:
        threading.Thread(target=warm_up, name="embedding-warmup", daemon=True).start()
    async with mcp_running():   # the MCP server's request handling (app/mcp_server.py)
        yield


app = FastAPI(
    title="Memoory API",
    description="Your purchases, always remembered.",
    version="0.1.0",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,  # needed so the browser sends the session cookie
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(health.router)
app.include_router(auth.router)
app.include_router(products.router)
app.include_router(documents.router)
app.include_router(documents.product_router)
app.include_router(ask.router)
app.include_router(notifications.router)
app.include_router(tokens.router)
# MCP for AI assistants: a plain ASGI route (not a FastAPI endpoint), all methods.
# Behind nginx it's /api/mcp. Requests need a personal access token (/tokens).
app.router.routes.append(Route("/mcp", endpoint=mcp_asgi))
# A2A agents: Bill Reader and Coverage Advisor (app/agents/). Cards are public,
# requests need the same personal access token as MCP.
mount_agent(app, bill_reader.PATH, bill_reader.CARD, bill_reader.BillReaderExecutor())
mount_agent(app, advisor.PATH, advisor.CARD, advisor.AdvisorExecutor())
