"""Hook registry and base types."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Awaitable, Callable


class HookPhase(str, Enum):
    PRE_TOOL = "pre_tool"
    POST_TOOL = "post_tool"
    PRE_QUERY = "pre_query"
    POST_QUERY = "post_query"
    STOP = "stop"


@dataclass
class HookResult:
    allow: bool = True
    message: str = ""
    inject_message: dict | None = None
    prevent_continuation: bool = False


@dataclass
class Hook:
    name: str
    phase: HookPhase
    fn: Callable[..., Awaitable[HookResult]]
    tool_filter: set[str] | None = None
    priority: int = 0


class HookRegistry:
    """Central registry for all hooks."""

    def __init__(self) -> None:
        self._hooks: dict[HookPhase, list[Hook]] = {phase: [] for phase in HookPhase}

    def register(self, hook: Hook) -> None:
        self._hooks[hook.phase].append(hook)
        self._hooks[hook.phase].sort(key=lambda h: h.priority, reverse=True)

    def unregister(self, name: str) -> None:
        for phase in HookPhase:
            self._hooks[phase] = [h for h in self._hooks[phase] if h.name != name]

    async def run_pre_tool(
        self, tool_name: str, arguments: dict, context: dict[str, Any],
    ) -> HookResult:
        combined = HookResult()
        for hook in self._hooks[HookPhase.PRE_TOOL]:
            if hook.tool_filter and tool_name not in hook.tool_filter:
                continue
            result = await hook.fn(tool_name=tool_name, arguments=arguments, context=context)
            if not result.allow:
                return result
            if result.message:
                combined.message += result.message + "\n"
        return combined

    async def run_post_tool(
        self, tool_name: str, arguments: dict, result: str, context: dict[str, Any],
    ) -> HookResult:
        combined = HookResult()
        messages: list[str] = []
        for hook in self._hooks[HookPhase.POST_TOOL]:
            if hook.tool_filter and tool_name not in hook.tool_filter:
                continue
            hr = await hook.fn(
                tool_name=tool_name, arguments=arguments, result=result, context=context,
            )
            if hr.message:
                messages.append(hr.message)
            if hr.inject_message:
                combined.inject_message = hr.inject_message
            if hr.prevent_continuation:
                combined.prevent_continuation = True
        combined.message = "\n".join(messages)
        return combined

    async def run_stop(self, messages: list[dict], context: dict[str, Any]) -> HookResult:
        combined = HookResult()
        for hook in self._hooks[HookPhase.STOP]:
            result = await hook.fn(messages=messages, context=context)
            if result.prevent_continuation:
                combined.prevent_continuation = True
            if result.inject_message:
                combined.inject_message = result.inject_message
            if result.message:
                combined.message += result.message + "\n"
        return combined

    def list_hooks(self) -> list[dict]:
        result = []
        for phase in HookPhase:
            for hook in self._hooks[phase]:
                result.append({
                    "name": hook.name,
                    "phase": phase.value,
                    "tools": list(hook.tool_filter) if hook.tool_filter else "all",
                })
        return result
