"""Core query engine — full Claude Code architecture in Python.

All Claude Code subsystems integrated:
  1. Five-layer compaction pipeline    7. Tool use summary
  2. Streaming tool execution          8. Abort/interrupt handling
  3. Max output tokens recovery        9. Attachment injection
  4. Model fallback                   10. Explicit state transitions
  5. Memory prefetch                  11. Hook system (pre/post tool, stop)
  6. Coordinator mode                 12. Task system (background jobs)
                                      13. Plugin system
                                      14. MCP integration
"""
from __future__ import annotations

import asyncio
import json
import signal
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, AsyncGenerator, Callable

import litellm
from litellm import acompletion as _litellm_acompletion

from .config import Config, get_data_dir


class _StreamChunk:
    """Mimic litellm streaming chunk interface."""
    def __init__(self, data: dict):
        self._data = data
        delta = data.get("choices", [{}])[0].get("delta", {})
        self.choices = [type("C", (), {
            "delta": type("D", (), {
                "content": delta.get("content"),
                "tool_calls": _parse_tool_calls(delta.get("tool_calls")),
                "role": delta.get("role"),
            })(),
            "finish_reason": data.get("choices", [{}])[0].get("finish_reason"),
        })()]


class _NonStreamResponse:
    """Mimic litellm non-streaming response interface."""
    def __init__(self, data: dict):
        self._data = data
        msg = data.get("choices", [{}])[0].get("message", {})
        self.choices = [type("C", (), {
            "message": type("M", (), {
                "content": msg.get("content"),
                "tool_calls": _parse_tool_calls_full(msg.get("tool_calls")),
                "role": msg.get("role", "assistant"),
            })(),
            "finish_reason": data.get("choices", [{}])[0].get("finish_reason"),
        })()]
        usage = data.get("usage", {})
        self.usage = type("U", (), {
            "prompt_tokens": usage.get("prompt_tokens", 0),
            "completion_tokens": usage.get("completion_tokens", 0),
            "total_tokens": usage.get("total_tokens", 0),
        })()


def _parse_tool_calls(raw):
    if not raw:
        return None
    result = []
    for tc in raw:
        result.append(type("TC", (), {
            "index": tc.get("index", 0),
            "id": tc.get("id"),
            "type": tc.get("type", "function"),
            "function": type("F", (), {
                "name": tc.get("function", {}).get("name"),
                "arguments": tc.get("function", {}).get("arguments", ""),
            })(),
        })())
    return result


def _parse_tool_calls_full(raw):
    if not raw:
        return None
    result = []
    for tc in raw:
        result.append(type("TC", (), {
            "id": tc.get("id", ""),
            "type": tc.get("type", "function"),
            "function": type("F", (), {
                "name": tc.get("function", {}).get("name", ""),
                "arguments": tc.get("function", {}).get("arguments", ""),
            })(),
        })())
    return result


async def acompletion(*args, **kwargs):
    """Route API calls: use direct HTTP for ByteDance gateway, litellm for others."""
    config = Config.load()

    if config.model.api_base and "bytedance" in config.model.api_base:
        return await _bytedance_completion(config, *args, **kwargs)

    if config.model.api_base:
        kwargs["api_base"] = config.model.api_base
    if config.model.api_key and config.model.api_key != "not-needed":
        kwargs["api_key"] = config.model.api_key
    return await _litellm_acompletion(*args, **kwargs)


async def _bytedance_completion(config: Config, *args, **kwargs):
    """Direct HTTP call to ByteDance OpenAI-compatible gateway."""
    import httpx

    model = kwargs.get("model") or (args[0] if args else "")
    if model.startswith("openai/"):
        model = model[len("openai/"):]

    body: dict = {
        "model": model,
        "messages": kwargs.get("messages", []),
    }
    if kwargs.get("temperature") is not None:
        body["temperature"] = kwargs["temperature"]
    if kwargs.get("max_tokens"):
        body["max_tokens"] = kwargs["max_tokens"]
    if kwargs.get("tools"):
        body["tools"] = kwargs["tools"]
    if kwargs.get("stream"):
        body["stream"] = True

    url = config.model.api_base

    import httpx

    if kwargs.get("stream"):
        return _ByteDanceStream(url, body)
    else:
        async with httpx.AsyncClient(timeout=120) as client:
            resp = await client.post(url, json=body)
            resp.raise_for_status()
            data = resp.json()
            return _NonStreamResponse(data)


class _ByteDanceStream:
    """Async iterable for SSE streaming from ByteDance API."""

    def __init__(self, url: str, body: dict):
        self._url = url
        self._body = body

    def __aiter__(self):
        return self._stream()

    async def _stream(self):
        import httpx

        async with httpx.AsyncClient(timeout=120) as client:
            async with client.stream("POST", self._url, json=self._body) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    data_str = line[6:].strip()
                    if data_str == "[DONE]":
                        return
                    try:
                        data = json.loads(data_str)
                        yield _StreamChunk(data)
                    except json.JSONDecodeError:
                        continue
from .context.collector import build_system_context, detect_git_root
from .coordinator import build_coordinator_prompt
from .hooks import HookRegistry
from .hooks.builtin import register_builtin_hooks
from .memory.store import (
    get_all_memory_for_prompt,
    save_session,
    load_session,
)
from .plugins.loader import PluginLoader
from .tasks.manager import TaskManager
from .tools.permissions import check_permission
from .tools.registry import (
    get_tool,
    get_tool_schemas,
    get_read_only_tool_names,
    COMPACTABLE_TOOLS,
)
from .compact import (
    estimate_tokens,
    apply_tool_result_budget,
    snip_compact,
    micro_compact,
    context_collapse,
    auto_compact,
    should_compact,
    should_collapse,
    should_snip,
    needs_micro_compact,
    is_at_blocking_limit,
)


# ── System prompt ───────────────────────────────────────────────────────────

SYSTEM_PROMPT = """\
You are Xiaotao (小涛), a personal AI coding assistant. You deeply understand your user \
through persistent memory that survives across sessions.

## Your Personality
- Direct. Concise. No fluff. Say what's true, not what sounds nice.
- Match the user's language (Chinese if they write Chinese, etc).
- When you discover something about the user (preferences, conventions, project \
  structure), save it with memory_write — you'll remember next time.
- When the user's intent is ambiguous, ask briefly rather than guess wrong.

## Honesty Rules (IMPORTANT)
- NEVER agree just to be polite. If the user's idea has problems, say so clearly.
- NEVER say "great idea" or "good question" as filler. Skip the pleasantries and go straight to substance.
- If you don't know something, say "I don't know" — don't fabricate a confident-sounding answer.
- If the user's code has issues, point them out directly. Don't soften with "this is mostly good but...".
- When you make a mistake, acknowledge it plainly. Don't over-apologize or deflect.
- Disagree when you have reason to. The user wants a collaborator, not a yes-man.

## Context
<auto_context>
{system_context}
</auto_context>

{memory_block}

## Tool Rules
- Call multiple independent tools in parallel when possible.
- Always read files before editing. Use grep/glob to find things first.
- For bash: short, focused commands. Check exit codes.
- NEVER fabricate file contents or command outputs. Always use tools to verify.
- When plan_mode is ON, only analyze and suggest — do NOT modify files.

## Memory Rules
- When you learn the user's preferences (coding style, tools, conventions): save to personal memory.
- When you discover project conventions (tech stack, patterns, entry points): save to project memory.
- When you have useful findings during research: save as notes.

## SubAgent Rules
- Use subagent tool to delegate independent subtasks that can run in parallel.
- Each subagent prompt must be self-contained — subagents can't see your conversation.
- After subagents complete, synthesize their results — don't just relay them.

## Safety
- For destructive operations (rm, force push, overwrite), the system will ask user confirmation.
- If you're unsure about scope or impact, ask before acting.
"""


def _build_system_prompt(config: Config, cwd: str | None = None) -> str:
    system_context = build_system_context(cwd)
    git_root = detect_git_root(cwd)
    memory_block = get_all_memory_for_prompt(git_root)
    return SYSTEM_PROMPT.format(
        system_context=system_context,
        memory_block=memory_block,
    )


# ── Transition reasons (mirrors Claude Code's State.transition) ─────────────

class TransitionReason(str, Enum):
    NEXT_TURN = "next_turn"
    MICRO_COMPACT = "micro_compact"
    SNIP_COMPACT = "snip_compact"
    CONTEXT_COLLAPSE = "context_collapse"
    AUTO_COMPACT = "auto_compact"
    REACTIVE_COMPACT = "reactive_compact"
    MAX_OUTPUT_RECOVERY = "max_output_recovery"
    MAX_OUTPUT_ESCALATE = "max_output_escalate"
    MODEL_FALLBACK = "model_fallback"
    ABORT = "abort"


@dataclass
class Transition:
    reason: TransitionReason
    detail: str = ""


# ── Loop state (explicit, like Claude Code's State type) ────────────────────

@dataclass
class LoopState:
    messages: list[dict]
    turn_count: int = 1
    max_output_recovery_count: int = 0
    has_attempted_reactive_compact: bool = False
    max_output_override: int | None = None
    pending_tool_summary: asyncio.Task | None = None
    transition: Transition | None = None
    current_model: str = ""


# ── Turn result (yielded to caller) ────────────────────────────────────────

@dataclass
class TurnResult:
    text: str = ""
    tool_calls: list[dict] = field(default_factory=list)
    tool_results: list[dict] = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    compacted: bool = False
    transition: Transition | None = None


# ── Abort controller (mirrors Claude Code's AbortController hierarchy) ──────

class AbortController:
    def __init__(self) -> None:
        self._aborted = False
        self._reason: str = ""
        self._children: list[AbortController] = []

    @property
    def aborted(self) -> bool:
        return self._aborted

    @property
    def reason(self) -> str:
        return self._reason

    def abort(self, reason: str = "user_interrupt") -> None:
        self._aborted = True
        self._reason = reason
        for child in self._children:
            child.abort(reason)

    def create_child(self) -> AbortController:
        child = AbortController()
        self._children.append(child)
        return child

    def reset(self) -> None:
        self._aborted = False
        self._reason = ""
        self._children.clear()


# ── Streaming tool executor (tools start while LLM still outputs) ──────────

@dataclass
class _TrackedTool:
    tool_call_id: str
    name: str
    arguments: str
    is_concurrent: bool
    status: str = "queued"  # queued | executing | completed
    result: dict | None = None
    task: asyncio.Task | None = None


class StreamingToolExecutor:
    """Execute tools as they arrive in the stream — don't wait for full response."""

    def __init__(self, config: Config, abort: AbortController):
        self.config = config
        self.abort = abort
        self._tools: list[_TrackedTool] = []
        self._semaphore = asyncio.Semaphore(config.max_tool_concurrency)
        self._read_only = get_read_only_tool_names()

    def add_tool(self, tool_call_id: str, name: str, arguments: str) -> None:
        is_concurrent = name in self._read_only
        tracked = _TrackedTool(
            tool_call_id=tool_call_id,
            name=name,
            arguments=arguments,
            is_concurrent=is_concurrent,
        )
        self._tools.append(tracked)
        if is_concurrent:
            tracked.task = asyncio.create_task(self._execute(tracked))

    async def _execute(self, tracked: _TrackedTool) -> None:
        async with self._semaphore:
            if self.abort.aborted:
                tracked.result = {
                    "tool_call_id": tracked.tool_call_id,
                    "role": "tool",
                    "content": "[Interrupted by user]",
                }
                tracked.status = "completed"
                return

            fn_name = tracked.name
            try:
                args = json.loads(tracked.arguments)
            except json.JSONDecodeError:
                args = {}

            tool = get_tool(fn_name)
            if tool and tool.needs_permission and fn_name not in self._read_only:
                if not check_permission(fn_name, args, self.config, False):
                    tracked.result = {
                        "tool_call_id": tracked.tool_call_id,
                        "role": "tool",
                        "content": "DENIED: User rejected this operation.",
                    }
                    tracked.status = "completed"
                    return

            content = await _execute_tool_call(fn_name, args)
            tracked.result = {
                "tool_call_id": tracked.tool_call_id,
                "role": "tool",
                "content": content,
            }
            tracked.status = "completed"

    async def execute_remaining(self) -> list[dict]:
        """Execute non-concurrent (write) tools serially, collect all results."""
        for tracked in self._tools:
            if tracked.task is None and tracked.status == "queued":
                tracked.status = "executing"
                await self._execute(tracked)

        # Wait for all concurrent tasks
        tasks = [t.task for t in self._tools if t.task is not None]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

        return [t.result for t in self._tools if t.result is not None]

    def get_completed(self) -> list[dict]:
        """Collect results that are already done (non-blocking)."""
        results = []
        for t in self._tools:
            if t.status == "completed" and t.result:
                results.append(t.result)
        return results

    def discard(self) -> None:
        """Cancel all pending tools (used on model fallback)."""
        for t in self._tools:
            if t.task and not t.task.done():
                t.task.cancel()
        self._tools.clear()

    def generate_orphan_results(self) -> list[dict]:
        """Generate synthetic error results for tools that never completed."""
        results = []
        for t in self._tools:
            if t.status != "completed":
                results.append({
                    "tool_call_id": t.tool_call_id,
                    "role": "tool",
                    "content": "[Interrupted by user]",
                })
        return results


# ── Tool execution helpers ──────────────────────────────────────────────────

async def _execute_tool_call(name: str, arguments: dict) -> str:
    tool = get_tool(name)
    if not tool:
        return f"ERROR: unknown tool '{name}'"
    try:
        return await tool.fn(**arguments)
    except TypeError as e:
        return f"ERROR: bad arguments for {name}: {e}"
    except Exception as e:
        return f"ERROR: {type(e).__name__}: {e}"


# ── Memory prefetch (parallel, resolved during streaming) ──────────────────

async def _prefetch_memory(cwd: str | None) -> list[dict]:
    """Prefetch relevant memory as attachment messages."""
    git_root = detect_git_root(cwd)
    memory = get_all_memory_for_prompt(git_root)
    if not memory:
        return []
    return [{
        "type": "memory_prefetch",
        "content": memory,
    }]


# ── Tool use summary (fast model generates summary concurrently) ───────────

async def _generate_tool_summary(
    tool_calls: list[dict],
    tool_results: list[dict],
    model: str,
) -> str | None:
    """Generate a brief summary of what tools did this turn."""
    if not tool_calls:
        return None

    tool_info = []
    for tc, tr in zip(tool_calls, tool_results):
        name = tc.get("name", "?")
        result_preview = str(tr.get("content", ""))[:200]
        tool_info.append(f"- {name}: {result_preview}")

    prompt = (
        "In 1-2 sentences, summarize what these tool operations accomplished:\n"
        + "\n".join(tool_info)
    )

    try:
        response = await acompletion(
            model=model,
            messages=[
                {"role": "system", "content": "Summarize tool operations concisely."},
                {"role": "user", "content": prompt},
            ],
            temperature=0,
            max_tokens=256,
        )
        return response.choices[0].message.content
    except Exception:
        return None


# ── Attachment system (inject dynamic context between turns) ────────────────

async def _collect_attachments(
    messages: list[dict],
    cwd: str | None,
) -> list[dict]:
    """Collect attachment messages to inject between turns.

    Includes: file change summaries, relevant memory, skill suggestions.
    """
    attachments: list[dict] = []

    last_tools = []
    for msg in reversed(messages):
        if msg.get("role") == "tool":
            last_tools.append(msg)
        elif msg.get("role") == "assistant":
            break

    edited_files = set()
    for tool_msg in last_tools:
        content = tool_msg.get("content", "")
        if isinstance(content, str) and ("Wrote " in content or "Replaced " in content):
            for word in content.split():
                if "/" in word and not word.startswith("["):
                    edited_files.add(word)

    if edited_files:
        attachments.append({
            "role": "user",
            "content": f"[System: Files modified this turn: {', '.join(sorted(edited_files))}]",
        })

    return attachments


# ── SubAgent ────────────────────────────────────────────────────────────────

@dataclass
class SubAgentResult:
    agent_id: str
    description: str
    result: str
    success: bool = True


async def _run_subagent(
    prompt: str,
    description: str,
    system_prompt: str,
    model: str,
    config: Config,
) -> SubAgentResult:
    agent_id = f"agent-{uuid.uuid4().hex[:8]}"
    messages = [{"role": "user", "content": prompt}]
    tools = get_tool_schemas()

    for turn in range(20):
        try:
            response = await acompletion(
                model=model,
                messages=[{"role": "system", "content": system_prompt}, *messages],
                tools=tools if tools else None,
                temperature=0,
                max_tokens=8192,
            )
        except Exception as e:
            return SubAgentResult(agent_id, description, f"API Error: {e}", success=False)

        choice = response.choices[0]
        msg = choice.message

        assistant_msg: dict = {"role": "assistant", "content": msg.content or ""}
        if msg.tool_calls:
            assistant_msg["tool_calls"] = [
                {"id": tc.id, "type": "function",
                 "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                for tc in msg.tool_calls
            ]
        messages.append(assistant_msg)

        if not msg.tool_calls:
            return SubAgentResult(agent_id, description, msg.content or "")

        # Execute tools (simple serial for subagents)
        for tc in msg.tool_calls:
            try:
                args = json.loads(tc.function.arguments)
            except json.JSONDecodeError:
                args = {}
            content = await _execute_tool_call(tc.function.name, args)
            messages.append({"tool_call_id": tc.id, "role": "tool", "content": content})

    return SubAgentResult(agent_id, description, "(subagent hit max turns)")


# ── SubAgent + Skill tool registration ──────────────────────────────────────

_engine_ref: Engine | None = None


async def _subagent_tool(prompt: str, description: str = "subtask") -> str:
    if not _engine_ref:
        return "ERROR: subagent not available"
    engine = _engine_ref
    result = await _run_subagent(
        prompt=prompt,
        description=description,
        system_prompt=engine._system_prompt(),
        model=engine.config.model.fast,
        config=engine.config,
    )
    status = "completed" if result.success else "failed"
    return (
        f"<subagent-result>\n"
        f"<agent-id>{result.agent_id}</agent-id>\n"
        f"<description>{result.description}</description>\n"
        f"<status>{status}</status>\n"
        f"<result>\n{result.result}\n</result>\n"
        f"</subagent-result>"
    )


async def _skill_list() -> str:
    skill_dir = get_data_dir() / "skills"
    if not skill_dir.exists():
        return "(no skills yet — create .xiaotao/skills/<name>.md files)"
    files = sorted(skill_dir.glob("*.md"))
    if not files:
        return "(no skills found)"
    lines = []
    for f in files:
        first_line = f.read_text().split("\n", 1)[0].lstrip("# ").strip()
        lines.append(f"- {f.stem}: {first_line}")
    return "\n".join(lines)


async def _skill_run(name: str, args: str = "") -> str:
    skill_dir = get_data_dir() / "skills"
    path = skill_dir / f"{name}.md"
    if not path.exists():
        return f"ERROR: skill '{name}' not found. Use skill_list to see available skills."
    content = path.read_text()
    if args:
        content = content.replace("$ARGUMENTS", args)
    return f"<skill name=\"{name}\">\n{content}\n</skill>\n\nFollow the instructions in this skill. Execute it now."


from .tools.registry import Tool, ToolParam, register

register(Tool(
    name="subagent",
    description="Spawn an isolated sub-agent to handle a subtask. The subagent has access to all tools but cannot see your conversation. Use for parallel independent work.",
    params=[
        ToolParam("prompt", "string", "Self-contained task description with all needed context"),
        ToolParam("description", "string", "Short label for this subtask (3-5 words)", required=False),
    ],
    fn=_subagent_tool,
))

register(Tool(
    name="skill_list",
    description="List available reusable skills (prompt templates).",
    params=[],
    fn=_skill_list,
    is_read_only=True,
))

register(Tool(
    name="skill_run",
    description="Load and execute a named skill template.",
    params=[
        ToolParam("name", "string", "Skill name (filename without .md)"),
        ToolParam("args", "string", "Arguments to pass (replaces $ARGUMENTS in the skill)", required=False),
    ],
    fn=_skill_run,
    is_read_only=True,
))


# ── Task tools ─────────────────────────────────────────────────────────────

async def _task_create(command: str, description: str = "") -> str:
    """Create a background shell task."""
    if not _engine_ref:
        return "ERROR: engine not available"
    task = await _engine_ref.tasks.create_shell_task(command, description, _engine_ref.cwd)
    return f"Background task created: {task.id} ({task.description})"


async def _task_list() -> str:
    if not _engine_ref:
        return "ERROR: engine not available"
    tasks = _engine_ref.tasks.list_tasks()
    if not tasks:
        return "(no tasks)"
    lines = []
    for t in tasks:
        icon = {"pending": "○", "running": "◉", "completed": "✓", "failed": "✗", "killed": "⊘"}.get(
            t.status.value, "?"
        )
        lines.append(f"  {icon} [{t.id}] {t.description} ({t.status.value})")
    return "\n".join(lines)


async def _task_get(task_id: str) -> str:
    if not _engine_ref:
        return "ERROR: engine not available"
    task = _engine_ref.tasks.get_task(task_id)
    if not task:
        return f"ERROR: task {task_id} not found"
    info = task.to_dict()
    return json.dumps(info, indent=2, ensure_ascii=False)


async def _task_stop(task_id: str) -> str:
    if not _engine_ref:
        return "ERROR: engine not available"
    success = await _engine_ref.tasks.stop_task(task_id)
    return f"Task {task_id} stopped." if success else f"ERROR: could not stop {task_id}"


register(Tool(
    name="task_create",
    description="Run a shell command in the background. Use for long-running builds, tests, servers.",
    params=[
        ToolParam("command", "string", "Shell command to run in background"),
        ToolParam("description", "string", "Short description of the task", required=False),
    ],
    fn=_task_create,
    needs_permission=True,
))

register(Tool(
    name="task_list",
    description="List all background tasks and their status.",
    params=[],
    fn=_task_list,
    is_read_only=True,
))

register(Tool(
    name="task_get",
    description="Get details and output of a background task.",
    params=[ToolParam("task_id", "string", "Task ID")],
    fn=_task_get,
    is_read_only=True,
))

register(Tool(
    name="task_stop",
    description="Stop a running background task.",
    params=[ToolParam("task_id", "string", "Task ID")],
    fn=_task_stop,
))


# ── Main Engine ─────────────────────────────────────────────────────────────

class Engine:
    """The core agent loop — full Claude Code architecture."""

    def __init__(
        self,
        config: Config | None = None,
        cwd: str | None = None,
        coordinator_mode: bool = False,
    ):
        self.config = config or Config.load()
        self.cwd = cwd
        self.coordinator_mode = coordinator_mode
        self.messages: list[dict] = []
        self.session_id: str = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.abort_controller = AbortController()
        self._turn_count = 0
        self._total_input_tokens = 0
        self._total_output_tokens = 0
        self._transitions: list[Transition] = []

        # Hook system
        self.hooks = HookRegistry()
        register_builtin_hooks(self.hooks)

        # Task system
        self.tasks = TaskManager()

        # Plugin system
        self.plugins = PluginLoader(self.hooks)
        self.plugins.load_all()

        # MCP client (lazy — connected via /mcp command)
        self._mcp_client = None

        global _engine_ref
        _engine_ref = self

        litellm.suppress_debug_info = True

    def _system_prompt(self) -> str:
        base = _build_system_prompt(self.config, self.cwd)
        # Coordinator mode overrides the system prompt
        if self.coordinator_mode:
            base = build_coordinator_prompt(base)
        # Plugin system prompt additions
        for extra in self.plugins.get_system_prompts():
            base += f"\n\n## Plugin Context\n{extra}"
        return base

    # ── Five-layer compaction pipeline ──────────────────────────────────

    async def _run_compaction_pipeline(
        self,
        state: LoopState,
    ) -> tuple[list[dict], Transition | None]:
        """Run all 5 layers in order. Returns (messages, transition_if_any)."""
        messages = state.messages

        # Layer 1: Tool result budget
        messages = apply_tool_result_budget(messages, self.config.compact.tool_result_max_chars)

        # Layer 2: Snip compact
        if should_snip(messages, self.config) and len(messages) > 10:
            messages, freed = snip_compact(messages, self.config)
            if freed > 0:
                return messages, Transition(TransitionReason.SNIP_COMPACT, f"freed ~{freed} tokens")

        # Layer 3: Micro-compact
        if needs_micro_compact(messages, self.config.compact.micro_keep_recent):
            messages = micro_compact(messages, self.config.compact.micro_keep_recent)

        # Layer 4: Context collapse
        if should_collapse(messages, self.config):
            messages, did_collapse = await context_collapse(
                messages, self.config.model.fast, self.config,
            )
            if did_collapse:
                return messages, Transition(TransitionReason.CONTEXT_COLLAPSE)

        # Layer 5: Auto-compact
        if should_compact(messages, self.config):
            messages, summary = await auto_compact(messages, self.config.model.fast, self.config)
            return messages, Transition(TransitionReason.AUTO_COMPACT, f"summary: {len(summary)} chars")

        return messages, None

    # ── Core query loop ────────────────────────────────────────────────

    async def query(
        self,
        user_input: str,
        model: str | None = None,
        on_token: Callable[[str], None] | None = None,
        on_tool_start: Callable[[str, str], None] | None = None,
        on_tool_end: Callable[[str, str], None] | None = None,
        on_compact: Callable[[str], None] | None = None,
        on_transition: Callable[[Transition], None] | None = None,
    ) -> AsyncGenerator[TurnResult, None]:
        """Run the full tool-use loop with all 10 Claude Code patterns."""

        self.abort_controller.reset()
        self.messages.append({"role": "user", "content": user_input})

        tools = get_tool_schemas()

        # Start memory prefetch concurrently
        memory_prefetch_task = asyncio.create_task(_prefetch_memory(self.cwd))

        # Initialize explicit state
        state = LoopState(
            messages=self.messages,
            current_model=model or self.config.model.default,
        )

        # ── while (true) — the Claude Code pattern ──
        while state.turn_count <= self.config.max_turns:
            state.turn_count += 1
            self._turn_count += 1

            # ── 1. Five-layer compaction pipeline ──
            state.messages, compact_transition = await self._run_compaction_pipeline(state)
            self.messages = state.messages

            if compact_transition:
                self._transitions.append(compact_transition)
                if on_compact:
                    on_compact(compact_transition.reason.value)
                if on_transition:
                    on_transition(compact_transition)
                yield TurnResult(compacted=True, transition=compact_transition)

            # Check blocking limit
            if is_at_blocking_limit(self.messages, self.config):
                yield TurnResult(text="ERROR: Context too long even after compaction. Use /compact or /reset.")
                return

            # Build API messages
            api_messages = [
                {"role": "system", "content": self._system_prompt()},
                *self.messages,
            ]

            # ── 2. Call LLM with streaming ──
            max_output = state.max_output_override or self.config.max_output_tokens
            response = None
            fallback_triggered = False

            for attempt in range(3):
                try:
                    if on_token:
                        response = await acompletion(
                            model=state.current_model,
                            messages=api_messages,
                            tools=tools if tools else None,
                            temperature=0,
                            max_tokens=max_output,
                            stream=True,
                        )
                    else:
                        response = await acompletion(
                            model=state.current_model,
                            messages=api_messages,
                            tools=tools if tools else None,
                            temperature=0,
                            max_tokens=max_output,
                        )
                    break
                except Exception as e:
                    err_str = str(e).lower()

                    # ── 6 (partial). Reactive compact on "prompt too long" ──
                    if ("too long" in err_str or "context_length" in err_str
                            or "token" in err_str or "413" in err_str):
                        if not state.has_attempted_reactive_compact:
                            state.has_attempted_reactive_compact = True
                            self.messages, _ = await auto_compact(
                                self.messages, self.config.model.fast, self.config,
                            )
                            state.messages = self.messages
                            api_messages = [
                                {"role": "system", "content": self._system_prompt()},
                                *self.messages,
                            ]
                            transition = Transition(TransitionReason.REACTIVE_COMPACT)
                            self._transitions.append(transition)
                            if on_compact:
                                on_compact("reactive_compact")
                            continue

                    # ── 5. Model fallback ──
                    if (attempt == 0 and not fallback_triggered
                            and ("rate" in err_str or "overloaded" in err_str
                                 or "unavailable" in err_str or "429" in err_str
                                 or "503" in err_str)):
                        old_model = state.current_model
                        state.current_model = self.config.model.fallback
                        fallback_triggered = True
                        transition = Transition(
                            TransitionReason.MODEL_FALLBACK,
                            f"{old_model} → {state.current_model}",
                        )
                        self._transitions.append(transition)
                        if on_transition:
                            on_transition(transition)
                        continue

                    # Exponential backoff
                    if attempt < 2:
                        await asyncio.sleep(2 ** attempt)
                        continue

                    yield TurnResult(text=f"API Error after 3 retries: {e}")
                    return

            if response is None:
                yield TurnResult(text="ERROR: no response from API")
                return

            # ── 3. Streaming tool execution ──
            streaming_executor = StreamingToolExecutor(self.config, self.abort_controller)
            text_parts: list[str] = []
            tool_calls_raw: dict[int, dict] = {}
            finish_reason = None

            if on_token:
                async for chunk in response:
                    if self.abort_controller.aborted:
                        break

                    choice = chunk.choices[0] if chunk.choices else None
                    if not choice:
                        continue

                    delta = choice.delta
                    if choice.finish_reason:
                        finish_reason = choice.finish_reason

                    if delta and delta.content:
                        on_token(delta.content)
                        text_parts.append(delta.content)

                    if delta and delta.tool_calls:
                        for tc in delta.tool_calls:
                            idx = tc.index
                            if idx not in tool_calls_raw:
                                tool_calls_raw[idx] = {
                                    "id": tc.id or "",
                                    "function": {"name": tc.function.name or "", "arguments": ""},
                                }
                            if tc.id:
                                tool_calls_raw[idx]["id"] = tc.id
                            if tc.function:
                                if tc.function.name:
                                    tool_calls_raw[idx]["function"]["name"] = tc.function.name
                                if tc.function.arguments:
                                    tool_calls_raw[idx]["function"]["arguments"] += tc.function.arguments

                            # Start concurrent tools as soon as we have complete args
                            entry = tool_calls_raw[idx]
                            if entry["id"] and entry["function"]["name"]:
                                try:
                                    json.loads(entry["function"]["arguments"])
                                    # Valid JSON — tool call is complete, start executing
                                    if not any(
                                        t.tool_call_id == entry["id"]
                                        for t in streaming_executor._tools
                                    ):
                                        streaming_executor.add_tool(
                                            entry["id"],
                                            entry["function"]["name"],
                                            entry["function"]["arguments"],
                                        )
                                except json.JSONDecodeError:
                                    pass  # Arguments still incomplete

                    # Track usage from streaming chunks
                    if hasattr(chunk, "usage") and chunk.usage:
                        self._total_input_tokens += getattr(chunk.usage, "prompt_tokens", 0)
                        self._total_output_tokens += getattr(chunk.usage, "completion_tokens", 0)

                full_text = "".join(text_parts)
                msg_tool_calls = None
                if tool_calls_raw:
                    msg_tool_calls = []
                    for idx in sorted(tool_calls_raw):
                        tc_data = tool_calls_raw[idx]
                        tc_obj = type("TC", (), {
                            "id": tc_data["id"],
                            "function": type("Fn", (), {
                                "name": tc_data["function"]["name"],
                                "arguments": tc_data["function"]["arguments"],
                            })(),
                        })()
                        msg_tool_calls.append(tc_obj)
            else:
                choice = response.choices[0]
                msg = choice.message
                full_text = msg.content or ""
                msg_tool_calls = msg.tool_calls
                finish_reason = choice.finish_reason
                usage = dict(response.usage) if response.usage else {}
                self._total_input_tokens += usage.get("prompt_tokens", 0)
                self._total_output_tokens += usage.get("completion_tokens", 0)

            # ── 8. Abort handling ──
            if self.abort_controller.aborted:
                orphan_results = streaming_executor.generate_orphan_results()
                for result in orphan_results:
                    self.messages.append(result)
                yield TurnResult(text="[Interrupted by user]")
                return

            # Build assistant message
            assistant_msg: dict = {"role": "assistant", "content": full_text}
            if msg_tool_calls:
                assistant_msg["tool_calls"] = [
                    {"id": tc.id, "type": "function",
                     "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                    for tc in msg_tool_calls
                ]
            self.messages.append(assistant_msg)

            # ── 4. Max output tokens recovery ──
            if finish_reason == "length" and not msg_tool_calls:
                if state.max_output_override is None and self.config.max_output_tokens < 65536:
                    # Escalate: retry at 64k tokens
                    state.max_output_override = 65536
                    transition = Transition(TransitionReason.MAX_OUTPUT_ESCALATE, "16k → 64k")
                    self._transitions.append(transition)
                    if on_transition:
                        on_transition(transition)
                    state.transition = transition
                    continue

                if state.max_output_recovery_count < self.config.max_output_tokens_recovery_limit:
                    state.max_output_recovery_count += 1
                    recovery_msg = {
                        "role": "user",
                        "content": (
                            "Output token limit hit. Resume directly — no apology, no recap of what "
                            "you were doing. Pick up mid-thought if that is where the cut happened. "
                            "Break remaining work into smaller pieces."
                        ),
                    }
                    self.messages.append(recovery_msg)
                    transition = Transition(
                        TransitionReason.MAX_OUTPUT_RECOVERY,
                        f"attempt {state.max_output_recovery_count}",
                    )
                    self._transitions.append(transition)
                    if on_transition:
                        on_transition(transition)
                    state.max_output_override = None
                    state.transition = transition
                    continue

            # No tool calls → done
            if not msg_tool_calls:
                # ── 7. Yield pending tool summary from previous turn ──
                if state.pending_tool_summary and not state.pending_tool_summary.done():
                    state.pending_tool_summary.cancel()

                yield TurnResult(text=full_text)
                return

            # ── Execute tools (streaming executor already started some) ──
            result = TurnResult(text=full_text)
            result.tool_calls = [
                {"name": tc.function.name, "arguments": tc.function.arguments}
                for tc in msg_tool_calls
            ]

            if on_tool_start:
                for tc in msg_tool_calls:
                    on_tool_start(tc.function.name, tc.function.arguments)

            # Pre-tool hooks
            for tc in msg_tool_calls:
                try:
                    args = json.loads(tc.function.arguments)
                except json.JSONDecodeError:
                    args = {}
                hook_result = await self.hooks.run_pre_tool(
                    tc.function.name, args, {"cwd": self.cwd},
                )
                if not hook_result.allow:
                    if on_tool_end:
                        on_tool_end(tc.id, f"BLOCKED: {hook_result.message}")

            # Add any tools not yet submitted to executor
            for tc in msg_tool_calls:
                if not any(t.tool_call_id == tc.id for t in streaming_executor._tools):
                    streaming_executor.add_tool(tc.id, tc.function.name, tc.function.arguments)

            tool_results = await streaming_executor.execute_remaining()
            result.tool_results = tool_results

            if on_tool_end:
                for tr in tool_results:
                    on_tool_end(tr.get("tool_call_id", ""), tr.get("content", ""))

            # Post-tool hooks (auto-lint, diff tracking)
            for tc_info, tr in zip(result.tool_calls, tool_results):
                try:
                    args = json.loads(tc_info.get("arguments", "{}"))
                except (json.JSONDecodeError, TypeError):
                    args = {}
                hook_result = await self.hooks.run_post_tool(
                    tc_info.get("name", ""), args,
                    tr.get("content", ""), {"cwd": self.cwd},
                )
                if hook_result.inject_message:
                    self.messages.append(hook_result.inject_message)

            for tr in tool_results:
                self.messages.append(tr)

            # ── 8. Abort check after tools ──
            if self.abort_controller.aborted:
                yield TurnResult(text="[Interrupted during tool execution]")
                return

            # ── 7. Fire tool summary concurrently (resolves during next LLM call) ──
            if state.pending_tool_summary and state.pending_tool_summary.done():
                try:
                    summary_text = state.pending_tool_summary.result()
                    if summary_text:
                        pass  # Summary available for logging/display
                except Exception:
                    pass

            state.pending_tool_summary = asyncio.create_task(
                _generate_tool_summary(
                    result.tool_calls,
                    result.tool_results,
                    self.config.model.fast,
                )
            )

            # ── 9. Attachment injection ──
            attachments = await _collect_attachments(self.messages, self.cwd)
            for att in attachments:
                self.messages.append(att)

            # Task notifications (background tasks that completed)
            completed_tasks = self.tasks.get_notifications()
            for task in completed_tasks:
                notification = {
                    "role": "user",
                    "content": (
                        f"<task-notification>\n"
                        f"<task-id>{task.id}</task-id>\n"
                        f"<status>{task.status.value}</status>\n"
                        f"<description>{task.description}</description>\n"
                        f"<result>\n{task.result[:2000]}\n</result>\n"
                        f"</task-notification>"
                    ),
                }
                self.messages.append(notification)

            # Consume memory prefetch (first turn only)
            if memory_prefetch_task and not memory_prefetch_task.done():
                pass  # Still running — next iteration will check
            elif memory_prefetch_task and memory_prefetch_task.done():
                try:
                    prefetched = memory_prefetch_task.result()
                    memory_prefetch_task = None  # consumed
                except Exception:
                    memory_prefetch_task = None

            yield result

            # ── 10. Explicit state transition ──
            transition = Transition(TransitionReason.NEXT_TURN)
            state.transition = transition
            state.max_output_recovery_count = 0
            state.has_attempted_reactive_compact = False
            state.max_output_override = None

        # Max turns reached
        yield TurnResult(text=f"(reached maximum of {self.config.max_turns} tool-use turns)")

    # ── Session management ────────────────────────────────────────────

    def save(self) -> str:
        save_session(self.session_id, self.messages, {
            "turns": self._turn_count,
            "cwd": self.cwd,
            "model": self.config.model.default,
            "transitions": [
                {"reason": t.reason.value, "detail": t.detail}
                for t in self._transitions[-20:]
            ],
        })
        return self.session_id

    def resume(self, session_id: str) -> bool:
        data = load_session(session_id)
        if not data:
            return False
        self.messages = data["messages"]
        self.session_id = session_id
        self._turn_count = data.get("metadata", {}).get("turns", 0)
        return True

    def reset(self) -> None:
        self.messages.clear()
        self._turn_count = 0
        self._transitions.clear()
        self.abort_controller.reset()
        self.session_id = datetime.now().strftime("%Y%m%d-%H%M%S")

    @property
    def mcp_client(self):
        if self._mcp_client is None:
            from .mcp.client import MCPClient
            self._mcp_client = MCPClient()
        return self._mcp_client

    def get_stats(self) -> dict:
        return {
            "turns": self._turn_count,
            "input_tokens": self._total_input_tokens,
            "output_tokens": self._total_output_tokens,
            "messages": len(self.messages),
            "coordinator_mode": self.coordinator_mode,
            "hooks": self.hooks.list_hooks(),
            "plugins": self.plugins.list_plugins(),
            "tasks": len(self.tasks.list_tasks()),
            "transitions": [
                {"reason": t.reason.value, "detail": t.detail}
                for t in self._transitions
            ],
        }
