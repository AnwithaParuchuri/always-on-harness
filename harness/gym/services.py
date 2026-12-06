"""Expose the original task's MCP services through the harness tool registry."""

from contextlib import asynccontextmanager
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from harness.tooling import Tool, ToolError, ToolInput


class Discover(ToolInput):
    service: str | None = None
    tool: str | None = None


class Call(ToolInput):
    service: str
    tool: str
    arguments: dict[str, Any]


def registry(servers):
    @asynccontextmanager
    async def session(service):
        if service not in servers:
            raise ToolError(f"Unknown service. Available services: {', '.join(sorted(servers))}")
        async with streamable_http_client(servers[service]) as (read, write, _):
            async with ClientSession(read, write) as client:
                await client.initialize()
                yield client

    async def discover(_state, request):
        if not request.service:
            return {"services": sorted(servers)}
        async with session(request.service) as client:
            tools = (await client.list_tools()).tools
        if not request.tool:
            return {"tools": [tool.name for tool in tools]}
        for tool in tools:
            if tool.name == request.tool:
                return {"description": tool.description, "input_schema": tool.inputSchema}
        raise ToolError(f"Unknown tool {request.tool!r} on {request.service!r}")

    async def call(_state, request):
        async with session(request.service) as client:
            result = await client.call_tool(request.tool, request.arguments)
        if result.isError:
            detail = "\n".join(block.text for block in result.content if block.type == "text")
            raise ToolError(detail or f"{request.service}.{request.tool} returned an MCP error")
        return result.model_dump(mode="json", exclude_none=True)

    return {
        "discover_service": Tool("List services, list tools on a named service, or inspect one named tool's input schema.",
                                 Discover, discover),
        "call_service": Tool("Call a discovered tool on an original task service using its input schema.", Call, call),
    }
