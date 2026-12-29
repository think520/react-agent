"""SSE transport — legacy MCP HTTP+SSE transport.

Wraps the official `mcp.client.sse.sse_client` context manager and
`mcp.ClientSession`.
"""

from __future__ import annotations

import logging
from typing import Any

# Optional lazy-loaded SDK symbols; module-level attributes remain patchable in tests.
ClientSession: Any = None
sse_client: Any = None

_MCP_INSTALL_HINT = (
    "MCP client support is optional and not installed in this runtime. "
    "Install it with: pip install -r requirements-mcp.txt"
)


def _resolve_mcp_sse_sdk() -> tuple[Any, Any]:
    session_cls = ClientSession
    client_fn = sse_client
    if session_cls is not None and client_fn is not None:
        return session_cls, client_fn
    try:
        from mcp import ClientSession as sdk_session_cls
        from mcp.client.sse import sse_client as sdk_client_fn
    except ImportError as exc:
        raise RuntimeError(_MCP_INSTALL_HINT) from exc
    return session_cls or sdk_session_cls, client_fn or sdk_client_fn

from .config import MCPServerConfig
from .transport_base import Transport

logger = logging.getLogger(__name__)


class SseTransport(Transport):
    """SSE-based HTTP transport (legacy MCP transport)."""

    def __init__(self, config: MCPServerConfig, timeout: int) -> None:
        self._config = config
        self._timeout = float(timeout)
        self._cm: Any = None
        self._session_cm: Any = None
        self._session: Any = None
        self._connected = False

    async def connect(self) -> None:
        if self._config.url is None:
            raise ValueError(
                f"server {self._config.name!r}: sse transport requires 'url'"
            )
        headers = self._config.headers or None

        session_cls, client_fn = _resolve_mcp_sse_sdk()
        try:
            self._cm = client_fn(
                url=self._config.url,
                headers=headers,
                timeout=self._timeout,
            )
        except TypeError:
            # Some SDK versions expect positional args; retry
            self._cm = client_fn(self._config.url)

        read, write = await self._cm.__aenter__()

        self._session_cm = session_cls(read, write)
        self._session = await self._session_cm.__aenter__()
        await self._session.initialize()
        self._connected = True
        logger.info("sse: connected to %s", self._config.url)

    async def disconnect(self) -> None:
        if self._session_cm is not None:
            try:
                await self._session_cm.__aexit__(None, None, None)
            except Exception as e:
                logger.debug("session close raised: %s", e)
        if self._cm is not None:
            try:
                await self._cm.__aexit__(None, None, None)
            except Exception as e:
                logger.debug("transport close raised: %s", e)
        self._session = None
        self._session_cm = None
        self._cm = None
        self._connected = False

    async def list_tools(self) -> list[dict[str, Any]]:
        if self._session is None:
            raise RuntimeError("not connected")
        result = await self._session.list_tools()
        return [
            {
                "name": tool.name,
                "description": tool.description or "",
                "inputSchema": tool.inputSchema or {"type": "object", "properties": {}},
            }
            for tool in result.tools
        ]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if self._session is None:
            raise RuntimeError("not connected")
        result = await self._session.call_tool(name, arguments or {})

        content: list[dict[str, Any]] = []
        for block in result.content or []:
            btype = getattr(block, "type", None)
            if btype == "text" and getattr(block, "text", None) is not None:
                content.append({"type": "text", "text": block.text})
            elif btype == "image" and hasattr(block, "data") and hasattr(block, "mimeType"):
                content.append(
                    {"type": "image", "data": block.data, "mimeType": block.mimeType}
                )
            elif btype == "resource" and hasattr(block, "resource"):
                content.append({"type": "resource", "resource": str(block.resource)})
            else:
                content.append({"type": "text", "text": str(block)})

        return {
            "content": content,
            "isError": bool(getattr(result, "isError", False)),
        }

    @property
    def is_connected(self) -> bool:
        return self._connected
