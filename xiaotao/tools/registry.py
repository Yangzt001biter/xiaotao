"""Tool registry — register, lookup, and convert tools to LLM function schemas."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Awaitable

_REGISTRY: dict[str, Tool] = {}

COMPACTABLE_TOOLS = {
    "file_read", "bash", "grep", "glob", "web_search",
    "file_edit", "file_write",
}


@dataclass
class ToolParam:
    name: str
    type: str
    description: str
    required: bool = True
    enum: list[str] | None = None


@dataclass
class Tool:
    name: str
    description: str
    params: list[ToolParam]
    fn: Callable[..., Awaitable[str]]
    is_read_only: bool = False
    needs_permission: bool = False
    max_result_size_chars: int = 0

    def is_concurrency_safe(self, arguments: dict | None = None) -> bool:
        return self.is_read_only

    def to_function_schema(self) -> dict[str, Any]:
        """Convert to the OpenAI-style function schema that litellm expects."""
        properties: dict[str, Any] = {}
        required = []
        for p in self.params:
            prop: dict[str, Any] = {"type": p.type, "description": p.description}
            if p.enum:
                prop["enum"] = p.enum
            properties[p.name] = prop
            if p.required:
                required.append(p.name)
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": {
                    "type": "object",
                    "properties": properties,
                    "required": required,
                },
            },
        }


def register(tool: Tool) -> Tool:
    _REGISTRY[tool.name] = tool
    return tool


def get_tool(name: str) -> Tool | None:
    return _REGISTRY.get(name)


def get_all_tools() -> list[Tool]:
    return list(_REGISTRY.values())


def get_tool_schemas() -> list[dict[str, Any]]:
    return [t.to_function_schema() for t in _REGISTRY.values()]


def get_read_only_tool_names() -> set[str]:
    return {t.name for t in _REGISTRY.values() if t.is_read_only}
