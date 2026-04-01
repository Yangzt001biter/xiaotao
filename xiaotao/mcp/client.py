"""MCP (Model Context Protocol) client — connect to external tool servers.

Learned from Claude Code's services/mcp/ (12,238 lines):
  MCP allows LLMs to use tools from external servers via a standard protocol.
  Each server exposes tools, resources, and prompts.

This is a simplified implementation for basic stdio-based MCP servers.
Full MCP spec: https://modelcontextprotocol.io/

Config in ~/.xiaotao/config.yaml:
  mcp:
    servers:
      - name: my-server
        command: node
        args: ["/path/to/server.js"]
"""
from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass, field
from typing import Any

from ..tools.registry import Tool, ToolParam, register as register_tool


@dataclass
class MCPServer:
    name: str
    command: str
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    connected: bool = False
    tools: list[dict] = field(default_factory=list)
    _process: Any = field(default=None, repr=False)
    _request_id: int = field(default=0, repr=False)


class MCPClient:
    """Manage connections to MCP servers."""

    def __init__(self) -> None:
        self._servers: dict[str, MCPServer] = {}

    async def connect(self, server: MCPServer) -> bool:
        """Start an MCP server process and initialize the connection."""
        try:
            env = {**os.environ, **server.env}
            proc = await asyncio.create_subprocess_exec(
                server.command, *server.args,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
            )
            server._process = proc

            init_result = await self._send_request(server, "initialize", {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "xiaotao", "version": "0.3.0"},
            })

            if init_result and "capabilities" in init_result:
                await self._send_notification(server, "notifications/initialized", {})
                tools_result = await self._send_request(server, "tools/list", {})
                if tools_result and "tools" in tools_result:
                    server.tools = tools_result["tools"]
                    self._register_mcp_tools(server)
                server.connected = True
                self._servers[server.name] = server
                return True

        except Exception:
            pass

        return False

    async def disconnect(self, name: str) -> None:
        server = self._servers.get(name)
        if server and server._process:
            server._process.terminate()
            try:
                await asyncio.wait_for(server._process.wait(), timeout=5)
            except asyncio.TimeoutError:
                server._process.kill()
            server.connected = False

    async def disconnect_all(self) -> None:
        for name in list(self._servers):
            await self.disconnect(name)

    async def call_tool(self, server_name: str, tool_name: str, arguments: dict) -> str:
        server = self._servers.get(server_name)
        if not server or not server.connected:
            return f"ERROR: MCP server '{server_name}' not connected"

        result = await self._send_request(server, "tools/call", {
            "name": tool_name,
            "arguments": arguments,
        })

        if result and "content" in result:
            parts = []
            for item in result["content"]:
                if item.get("type") == "text":
                    parts.append(item["text"])
            return "\n".join(parts) if parts else "(empty result)"

        return f"ERROR: MCP tool call failed"

    async def _send_request(self, server: MCPServer, method: str, params: dict) -> dict | None:
        if not server._process or not server._process.stdin or not server._process.stdout:
            return None

        server._request_id += 1
        request = {
            "jsonrpc": "2.0",
            "id": server._request_id,
            "method": method,
            "params": params,
        }

        line = json.dumps(request) + "\n"
        server._process.stdin.write(line.encode())
        await server._process.stdin.drain()

        try:
            response_line = await asyncio.wait_for(
                server._process.stdout.readline(), timeout=30,
            )
            response = json.loads(response_line.decode())
            return response.get("result")
        except Exception:
            return None

    async def _send_notification(self, server: MCPServer, method: str, params: dict) -> None:
        if not server._process or not server._process.stdin:
            return

        notification = {
            "jsonrpc": "2.0",
            "method": method,
            "params": params,
        }
        line = json.dumps(notification) + "\n"
        server._process.stdin.write(line.encode())
        await server._process.stdin.drain()

    def _register_mcp_tools(self, server: MCPServer) -> None:
        """Register MCP server tools as Xiaotao tools."""
        for tool_def in server.tools:
            tool_name = f"mcp_{server.name}_{tool_def['name']}"
            params = []
            schema = tool_def.get("inputSchema", {})
            properties = schema.get("properties", {})
            required = set(schema.get("required", []))

            for param_name, param_def in properties.items():
                params.append(ToolParam(
                    name=param_name,
                    type=param_def.get("type", "string"),
                    description=param_def.get("description", ""),
                    required=param_name in required,
                ))

            srv_name = server.name
            orig_tool_name = tool_def["name"]

            async def _call(srv=srv_name, tn=orig_tool_name, **kwargs) -> str:
                return await self.call_tool(srv, tn, kwargs)

            register_tool(Tool(
                name=tool_name,
                description=f"[MCP:{server.name}] {tool_def.get('description', '')}",
                params=params,
                fn=_call,
            ))

    def list_servers(self) -> list[dict]:
        return [
            {
                "name": s.name,
                "connected": s.connected,
                "tools": len(s.tools),
                "tool_names": [t["name"] for t in s.tools],
            }
            for s in self._servers.values()
        ]
