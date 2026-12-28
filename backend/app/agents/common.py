"""Shared A2A plumbing: agent cards, the caller's identity, and mounting an agent."""
import uuid

from a2a.server.agent_execution import AgentExecutor
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import (DefaultServerCallContextBuilder, create_agent_card_routes,
                               create_jsonrpc_routes)
from a2a.server.context import ServerCallContext
from a2a.server.tasks import InMemoryTaskStore
from a2a.types import (AgentCapabilities, AgentCard, AgentInterface, AgentProvider, AgentSkill,
                       HTTPAuthSecurityScheme, SecurityRequirement, SecurityScheme, StringList)
from fastapi import FastAPI
from starlette.requests import Request
from starlette.routing import Route

from app.config import settings
from app.token_auth import USER_KEY, TokenAuth, bearer_token

CARD_PATH = "/.well-known/agent-card.json"   # the A2A standard place for an agent card
PROTOCOL_VERSION = "1.0"


def build_card(*, name: str, description: str, path: str, skills: list[AgentSkill],
               input_modes: list[str]) -> AgentCard:
    """An Agent Card: the agent's public description (what it does, where, how to sign in).

    Args:
        name: Display name.
        description: What the agent does, for other agents and people.
        path: Where it's mounted in the API, e.g. "/a2a/advisor".
        skills: What it can do, with examples.
        input_modes: MIME types it accepts, e.g. ["text/plain", "application/pdf"].
    """
    return AgentCard(
        name=name,
        description=description,
        version="1.0.0",
        provider=AgentProvider(organization="Memoory", url=settings.public_api_url),
        supported_interfaces=[AgentInterface(url=settings.public_api_url.rstrip("/") + path,
                                             protocol_binding="JSONRPC",
                                             protocol_version=PROTOCOL_VERSION)],
        capabilities=AgentCapabilities(streaming=False, push_notifications=False),
        # Same personal access tokens as the MCP server ("Connect AI" in the app).
        security_schemes={"memoory_token": SecurityScheme(http_auth_security_scheme=HTTPAuthSecurityScheme(
            scheme="bearer", bearer_format="mem_...",
            description="A Memoory personal access token (Connect AI in the app)."))},
        security_requirements=[SecurityRequirement(schemes={"memoory_token": StringList()})],
        default_input_modes=input_modes,
        default_output_modes=["text/plain", "application/json"],
        skills=skills,
    )


class MemooryContextBuilder(DefaultServerCallContextBuilder):
    """Passes the token owner (checked by TokenAuth) and their token to the agent."""

    def build(self, request: Request) -> ServerCallContext:
        """The default context, plus `user_id` and `token` in its state."""
        context = super().build(request)
        context.state["user_id"] = request.scope[USER_KEY]
        # Kept so the Advisor can call the Bill Reader on the user's behalf.
        context.state["token"] = bearer_token(request.scope)
        return context


def caller(context: ServerCallContext) -> uuid.UUID:
    """The user the request is for (every query filters by this id)."""
    return context.state["user_id"]


def mount_agent(app: FastAPI, path: str, card: AgentCard, executor: AgentExecutor) -> None:
    """Serve an agent: its card (public) and its JSON-RPC endpoint (token required).

    Args:
        app: The FastAPI app.
        path: Mount path, e.g. "/a2a/advisor".
        card: The agent's card.
        executor: The agent's logic.
    """
    handler = DefaultRequestHandler(agent_executor=executor, task_store=InMemoryTaskStore(),
                                    agent_card=card)
    for route in create_agent_card_routes(card, card_url=path + CARD_PATH):
        app.router.routes.append(route)
    for route in create_jsonrpc_routes(handler, rpc_url=path, context_builder=MemooryContextBuilder()):
        if isinstance(route, Route):
            route.app = TokenAuth(route.app)   # 401 before any agent code runs
        app.router.routes.append(route)
