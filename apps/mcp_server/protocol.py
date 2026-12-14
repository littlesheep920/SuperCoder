"""Minimal JSON-RPC 2.0 line-delimited stdio MCP protocol implementation (stdlib only)."""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, TextIO

__all__ = [
    "SUPPORTED_PROTOCOL_VERSIONS",
    "McpServer",
    "Tool",
    "ToolError",
    "ToolResult",
]

SUPPORTED_PROTOCOL_VERSIONS: tuple[str, ...] = (
    "2025-06-18",
    "2025-03-26",
    "2024-11-05",
)


class ToolError(RuntimeError):
    """Expected tool execution error surfaced as an MCP tool result with isError=true."""


@dataclass(frozen=True, slots=True)
class ToolResult:
    text: str
    structured: dict[str, Any] = field(default_factory=dict)
    is_error: bool = False


@dataclass(frozen=True, slots=True)
class Tool:
    name: str
    description: str
    input_schema: dict[str, Any]
    handler: Callable[[dict[str, Any]], ToolResult]


class McpServer:
    """Line-delimited JSON-RPC 2.0 MCP server over stdin/stdout."""

    def __init__(self, *, name: str = "supercoder-mcp", version: str = "1.0.0", tools: list[Tool]) -> None:
        self._name = name
        self._version = version
        self._tools: dict[str, Tool] = {t.name: t for t in tools}

    def handle_message(self, raw: Mapping[str, Any]) -> dict[str, Any] | None:
        if raw.get("jsonrpc") != "2.0":
            return _error(raw.get("id"), -32600, "Invalid Request: jsonrpc must be '2.0'")

        method = raw.get("method")
        msg_id = raw.get("id")
        params = raw.get("params") if isinstance(raw.get("params"), Mapping) else {}

        # Notifications carry no id and must never receive a response.
        if msg_id is None:
            return None

        if method == "initialize":
            requested = str(params.get("protocolVersion") or SUPPORTED_PROTOCOL_VERSIONS[0])
            negotiated = (
                requested if requested in SUPPORTED_PROTOCOL_VERSIONS else SUPPORTED_PROTOCOL_VERSIONS[0]
            )
            return _result(
                msg_id,
                {
                    "protocolVersion": negotiated,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": self._name, "version": self._version},
                },
            )

        if method == "ping":
            return _result(msg_id, {})

        if method == "tools/list":
            return _result(
                msg_id,
                {
                    "tools": [
                        {
                            "name": tool.name,
                            "description": tool.description,
                            "inputSchema": tool.input_schema,
                        }
                        for tool in self._tools.values()
                    ]
                },
            )

        if method == "tools/call":
            tool_name = params.get("name")
            arguments = params.get("arguments")
            if not isinstance(tool_name, str) or tool_name not in self._tools:
                return _error(msg_id, -32602, f"Unknown tool: {tool_name!r}")
            if arguments is None:
                arguments = {}
            if not isinstance(arguments, dict):
                return _tool_error_result(msg_id, "arguments must be a JSON object")

            tool = self._tools[tool_name]
            missing = [
                req for req in tool.input_schema.get("required", []) if req not in arguments
            ]
            if missing:
                return _tool_error_result(msg_id, f"Missing required arguments: {', '.join(missing)}")

            try:
                outcome = tool.handler(arguments)
            except ToolError as exc:
                return _tool_error_result(msg_id, str(exc))
            except Exception as exc:  # noqa: BLE001
                return _tool_error_result(msg_id, f"Tool failed: {type(exc).__name__}: {exc}")

            payload: dict[str, Any] = {
                "content": [{"type": "text", "text": outcome.text}],
                "isError": outcome.is_error,
            }
            if outcome.structured:
                payload["structuredContent"] = outcome.structured
            return _result(msg_id, payload)

        return _error(msg_id, -32601, f"Method not found: {method!r}")

    def serve_stdio(self, stdin: TextIO | None = None, stdout: TextIO | None = None) -> None:
        inp = stdin or sys.stdin
        out = stdout or sys.stdout
        for line in inp:
            stripped = line.strip()
            if not stripped:
                continue
            try:
                parsed = json.loads(stripped)
            except json.JSONDecodeError:
                response = _error(None, -32700, "Parse error")
            else:
                if not isinstance(parsed, dict):
                    response = _error(None, -32600, "Invalid Request")
                else:
                    response = self.handle_message(parsed)
            if response is not None:
                out.write(json.dumps(response, ensure_ascii=False) + "\n")
                out.flush()


def _result(msg_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _error(msg_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def _tool_error_result(msg_id: Any, message: str) -> dict[str, Any]:
    return _result(
        msg_id,
        {"content": [{"type": "text", "text": message}], "isError": True},
    )
