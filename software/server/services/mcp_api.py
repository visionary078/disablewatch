"""Authenticated MCP tools; provider keys never leave the server."""

import asyncio
import base64
import binascii
import hashlib
import hmac
import json
import os
from contextlib import asynccontextmanager
from typing import Literal

import httpx
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from minicpmo_runner import sanitize_chat
from services.chat_turns import ChatTurnStore


def _client_tokens(server_token: str, runner) -> dict[str, str]:
    try:
        tokens = json.loads(os.getenv("MCP_CLIENT_TOKENS", "{}"))
    except (TypeError, ValueError) as exc:
        raise ValueError("MCP_CLIENT_TOKENS must be a JSON object") from exc
    if not isinstance(tokens, dict):
        raise ValueError("MCP_CLIENT_TOKENS must map client names to access tokens")
    forbidden = {server_token, os.getenv("MODEL_API_KEY", ""), getattr(runner, "api_key", "")}
    forbidden.update(value for name, value in os.environ.items() if name.endswith("_API_KEY"))
    gateway = getattr(runner, "gateway", None)
    forbidden.update(getattr(p, "api_key", "") for p in (getattr(gateway, "profiles", {}) or {}).values())
    if any(not isinstance(name, str) or not name or len(name) > 64
           or not isinstance(token, str) or len(token) < 32 or len(token) > 256
           or token in forbidden for name, token in tokens.items()):
        raise ValueError("MCP clients require unique 32-256 character access tokens, separate from server keys")
    if len(set(tokens.values())) != len(tokens):
        raise ValueError("Each MCP client must have a different access token")
    return tokens


class MCPAccess:
    def __init__(self, app, tokens, body_limit):
        self.app, self.tokens, self.body_limit = app, tokens, body_limit

    async def __call__(self, scope, receive, send):
        request = Request(scope)
        if self.app is None:
            return await JSONResponse({"detail": "MCP is not configured"}, status_code=503)(scope, receive, send)
        scheme, _, supplied = request.headers.get("authorization", "").partition(" ")
        client = None
        if scheme.lower() == "bearer" and supplied:
            for name, expected in self.tokens.items():
                if hmac.compare_digest(expected.encode(), supplied.encode()):
                    client = name
        if client is None:
            return await JSONResponse({"detail": "Invalid MCP access token"}, status_code=401,
                                      headers={"WWW-Authenticate": "Bearer"})(scope, receive, send)
        scope = dict(scope, mcp_client_id=client)
        if scope["method"] == "POST":
            chunks, total = [], 0
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                block = message.get("body", b"")
                total += len(block)
                if total > self.body_limit:
                    return await JSONResponse({"detail": "MCP request too large"}, status_code=413)(scope, receive, send)
                chunks.append(block)
                if not message.get("more_body", False):
                    break
            body = b"".join(chunks)
            consumed = False
            original_receive = receive
            async def replay():
                nonlocal consumed
                if not consumed:
                    consumed = True
                    return {"type": "http.request", "body": body, "more_body": False}
                return await original_receive()
            receive = replay
        await self.app(scope, receive, send)


def install_mcp(app, runner, server_token: str, upload_limit: int) -> None:
    tokens = _client_tokens(server_token, runner)
    limit = ((upload_limit + 2) // 3) * 4 + 65536
    if not tokens or not server_token:
        app.router.routes.append(Route("/mcp", MCPAccess(None, {}, limit), methods=["GET", "POST", "DELETE"]))
        return

    from mcp.server.fastmcp import Context, FastMCP
    from mcp.server.fastmcp.exceptions import ToolError
    from mcp.server.transport_security import TransportSecuritySettings

    hosts = [s.strip() for s in os.getenv("MCP_ALLOWED_HOSTS", "localhost,127.0.0.1,[::1],localhost:*,127.0.0.1:*,[::1]:*").split(",") if s.strip()]
    origins = [s.strip() for s in os.getenv("MCP_ALLOWED_ORIGINS", "http://localhost,http://127.0.0.1,http://[::1],http://localhost:*,http://127.0.0.1:*,http://[::1]:*").split(",") if s.strip()]
    mcp = FastMCP("See Next Step", stateless_http=True, json_response=True,
                  transport_security=TransportSecuritySettings(allowed_hosts=hosts, allowed_origins=origins))
    conversations = ChatTurnStore()

    def session(ctx, supplied):
        request = ctx.request_context.request
        client = request.scope.get("mcp_client_id") if request else None
        if not client:
            raise ToolError("MCP client identity is missing")
        value = json.dumps(["mcp", client, str(supplied or "default")[:128]], ensure_ascii=False)
        return hashlib.sha256(value.encode()).hexdigest()

    async def call_api(path, *, data, files=None):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost",
                                     headers={"X-App-Token": server_token}) as client:
            response = await client.post(path, data=data, files=files)
        if response.status_code >= 400:
            raise ToolError(f"Service request failed (HTTP {response.status_code})")
        payload = response.json()
        if payload.get("status") == "error":
            raise ToolError("Model request failed; contact the service administrator")
        return payload

    @mcp.tool()
    async def analyze_image(image_base64: str, ctx: Context, spoken_text: str = "",
                            session_id: str = "default", mime_type: Literal["image/jpeg", "image/png", "image/webp"] = "image/jpeg",
                            mode: Literal["live", "precise"] = "precise", tof_mm: str = "") -> dict:
        """Analyze a supplied image and optional spoken request. No model API key is required."""
        if len(image_base64) > ((upload_limit + 2) // 3) * 4:
            raise ToolError("Image exceeds the upload limit")
        try:
            content = base64.b64decode(image_base64, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ToolError("Image must use valid base64") from exc
        if not content or len(content) > upload_limit:
            raise ToolError("Image is empty or exceeds the upload limit")
        suffix = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}[mime_type]
        payload = await call_api("/infer", data={"session_id": session(ctx, session_id),
            "spoken_text": spoken_text[:120], "mode": mode, "client": "mcp", "tof_mm": tof_mm[:16]},
            files={"image": (f"scene.{suffix}", content, mime_type)})
        return {k: payload[k] for k in ("status", "result", "task", "sensors", "speak", "state_current") if k in payload}

    @mcp.tool()
    async def cancel_task(ctx: Context, session_id: str = "default") -> dict:
        """Cancel this caller's search, including results still being processed."""
        return await call_api("/task/cancel", data={"session_id": session(ctx, session_id)})

    @mcp.tool()
    async def ask_question(text: str, ctx: Context, session_id: str = "default") -> dict:
        """Ask a text-only question. This tool does not inspect a scene or provide visual navigation."""
        spoken = text.strip()[:200]
        if not spoken:
            raise ToolError("Question is empty")
        sid = session(ctx, session_id)
        try:
            speech = sanitize_chat(await asyncio.to_thread(runner.chat_reply, spoken, conversations.recent(sid)))
        except Exception as exc:
            raise ToolError("Model request failed; contact the service administrator") from exc
        conversations.append(sid, spoken, speech)
        return {"speech": speech}

    transport = mcp.streamable_http_app()
    app.router.routes.append(Route("/mcp", MCPAccess(transport, tokens, limit), methods=["GET", "POST", "DELETE"]))
    previous_lifespan = app.router.lifespan_context
    @asynccontextmanager
    async def lifespan(host_app):
        async with previous_lifespan(host_app):
            async with mcp.session_manager.run():
                yield
    app.router.lifespan_context = lifespan
