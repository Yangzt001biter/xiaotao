"""Five-layer context compaction pipeline — learned from Claude Code's query.ts.

Layer 1: Tool Result Budget
  → Enforce per-tool-result size limits; truncate oversized results

Layer 2: Snip Compact
  → Remove oldest message groups (user+assistant+tool) when past snip threshold

Layer 3: Micro-Compact (every turn)
  → Replace old tool results with placeholders: "[Previous: used {tool}]"
  → Keeps recent N tool results intact

Layer 4: Context Collapse
  → Summarize old conversation segments in-place, keep recent context intact

Layer 5: Auto-Compact (when approaching token limit)
  → Full LLM summary → replace all messages → reinject context

Reference: Claude Code src/services/compact/
"""
from __future__ import annotations

import json
from typing import Any

from .config import Config


def estimate_tokens(messages: list[dict]) -> int:
    """Rough token estimate: ~4 chars per token, padded by 4/3 for safety."""
    total = 0
    for m in messages:
        content = m.get("content", "")
        if isinstance(content, str):
            total += len(content)
        elif isinstance(content, list):
            total += len(json.dumps(content, ensure_ascii=False))
        for tc in m.get("tool_calls", []):
            if isinstance(tc, dict):
                total += len(json.dumps(tc, ensure_ascii=False))
    return int(total / 4 * (4 / 3))


# ── Layer 1: Tool Result Budget ─────────────────────────────────────────────

def apply_tool_result_budget(
    messages: list[dict],
    max_chars: int = 20_000,
) -> list[dict]:
    """Truncate oversized tool results to a max character budget."""
    for i, msg in enumerate(messages):
        if msg.get("role") != "tool":
            continue
        content = msg.get("content", "")
        if isinstance(content, str) and len(content) > max_chars:
            truncated = content[:max_chars]
            messages[i] = {
                **msg,
                "content": truncated + f"\n... [truncated, {len(content)} chars total]",
            }
    return messages


# ── Layer 2: Snip Compact ───────────────────────────────────────────────────

def snip_compact(
    messages: list[dict],
    config: Config,
) -> tuple[list[dict], int]:
    """Remove oldest message groups when past snip threshold.

    Returns (new_messages, tokens_freed).
    """
    tokens = estimate_tokens(messages)
    threshold = int(config.context_token_limit * config.compact.snip_threshold)
    if tokens <= threshold or len(messages) < 6:
        return messages, 0

    snip_count = max(2, len(messages) // 5)
    keep_first = messages[0] if messages and messages[0].get("role") == "system" else None

    snipped = messages[snip_count:]
    if keep_first and (not snipped or snipped[0].get("role") != "system"):
        snipped = [keep_first] + snipped

    boundary_msg = {
        "role": "user",
        "content": f"[{snip_count} older messages removed to save context space]",
    }
    result = [snipped[0], boundary_msg] + snipped[1:] if snipped else [boundary_msg]

    freed = tokens - estimate_tokens(result)
    return result, freed


# ── Layer 3: Micro-Compact ──────────────────────────────────────────────────

def micro_compact(messages: list[dict], keep_recent: int = 6) -> list[dict]:
    """Replace old tool results with short placeholders.

    Keeps the most recent `keep_recent` tool results intact.
    Older ones get replaced with "[Previous: used {tool_name}]".
    """
    tool_result_indices: list[int] = []
    for i, msg in enumerate(messages):
        if msg.get("role") == "tool":
            tool_result_indices.append(i)

    if len(tool_result_indices) <= keep_recent:
        return messages

    indices_to_compact = tool_result_indices[:-keep_recent]

    for idx in indices_to_compact:
        msg = messages[idx]
        content = msg.get("content", "")
        if isinstance(content, str) and content.startswith("[Previous:"):
            continue

        tool_name = _find_tool_name_for_result(messages, msg.get("tool_call_id", ""))
        preview = ""
        if isinstance(content, str):
            first_line = content.split("\n")[0][:80]
            preview = f" → {first_line}"

        messages[idx] = {
            **msg,
            "content": f"[Previous: used {tool_name}{preview}]",
        }

    return messages


def _find_tool_name_for_result(messages: list[dict], tool_call_id: str) -> str:
    if not tool_call_id:
        return "tool"
    for msg in reversed(messages):
        if msg.get("role") != "assistant":
            continue
        for tc in msg.get("tool_calls", []):
            if isinstance(tc, dict) and tc.get("id") == tool_call_id:
                return tc.get("function", {}).get("name", "tool")
    return "tool"


# ── Layer 4: Context Collapse ───────────────────────────────────────────────

async def context_collapse(
    messages: list[dict],
    model: str,
    config: Config,
) -> tuple[list[dict], bool]:
    """Summarize older segments while preserving recent messages intact.

    Splits messages into old (to summarize) and recent (to keep).
    Returns (new_messages, did_collapse).
    """
    tokens = estimate_tokens(messages)
    threshold = int(config.context_token_limit * config.compact.context_collapse_threshold)
    if tokens <= threshold or len(messages) < 10:
        return messages, False

    split_point = len(messages) * 2 // 3
    old_segment = messages[:split_point]
    recent_segment = messages[split_point:]

    from .engine import acompletion

    collapse_prompt = (
        "Summarize this conversation segment concisely. Preserve: file paths, "
        "function names, decisions made, errors encountered, and current state. "
        "Format as bullet points."
    )

    try:
        response = await acompletion(
            model=model,
            messages=[
                {"role": "system", "content": "You are a context summarizer. Be concise but precise."},
                *old_segment,
                {"role": "user", "content": collapse_prompt},
            ],
            temperature=0,
            max_tokens=2048,
        )
        summary = response.choices[0].message.content or ""
    except Exception:
        return messages, False

    collapsed = [
        {
            "role": "user",
            "content": f"[Context collapsed — earlier conversation summary]\n{summary}",
        },
    ]

    return collapsed + recent_segment, True


# ── Layer 5: Auto-Compact ───────────────────────────────────────────────────

COMPACT_SYSTEM = """\
You are a conversation compactor. Summarize the conversation into a concise \
context document that preserves all critical information for continuing work.

Include:
1. What the user is working on and their goal
2. Key decisions made and their rationale
3. Files modified/read and their current state
4. Any errors encountered and how they were resolved
5. Pending work or next steps
6. New things learned about the user or project (preferences, conventions)

Format as a structured summary. Be factual and specific — include file paths, \
function names, and concrete details. Do NOT include pleasantries or meta-commentary."""


async def auto_compact(
    messages: list[dict],
    model: str,
    config: Config,
) -> tuple[list[dict], str]:
    """Full compaction: LLM summarizes → messages reset → reinject context."""
    from .engine import acompletion

    compact_request = messages + [
        {"role": "user", "content": "Summarize this conversation for continuity. Be specific and detailed."}
    ]

    try:
        response = await acompletion(
            model=model,
            messages=[{"role": "system", "content": COMPACT_SYSTEM}, *compact_request],
            temperature=0,
            max_tokens=4096,
        )
        summary = response.choices[0].message.content or ""
    except Exception:
        summary = _fallback_summary(messages)

    await _extract_and_save_memories(messages, model)

    new_messages = [
        {
            "role": "user",
            "content": (
                f"[Context from previous conversation — compacted to save tokens]\n\n"
                f"{summary}\n\n"
                f"[Continue from where we left off. The above is a summary, not a new request.]"
            ),
        },
    ]

    return new_messages, summary


async def _extract_and_save_memories(messages: list[dict], model: str) -> None:
    """Before compaction, extract important learnings and save to memory."""
    from .engine import acompletion
    from .tools.registry import get_tool_schemas, get_tool

    extract_prompt = (
        "Review this conversation. If you learned anything new about the user "
        "(preferences, coding style, project conventions), call memory_write to save it. "
        "If nothing new, just say 'nothing new'."
    )

    try:
        response = await acompletion(
            model=model,
            messages=[
                {"role": "system", "content": "Extract and save new learnings from conversations."},
                *messages[-20:],
                {"role": "user", "content": extract_prompt},
            ],
            tools=get_tool_schemas(),
            temperature=0,
            max_tokens=2048,
        )
        msg = response.choices[0].message
        if msg.tool_calls:
            for tc in msg.tool_calls:
                if tc.function.name == "memory_write":
                    try:
                        args = json.loads(tc.function.arguments)
                        tool = get_tool("memory_write")
                        if tool:
                            await tool.fn(**args)
                    except Exception:
                        pass
    except Exception:
        pass


def _fallback_summary(messages: list[dict]) -> str:
    user_msgs = [m["content"] for m in messages if m.get("role") == "user" and isinstance(m.get("content"), str)]
    return "Previous conversation topics:\n" + "\n".join(f"- {m[:100]}" for m in user_msgs[-10:])


# ── Pipeline orchestration (called by engine) ──────────────────────────────

def should_compact(messages: list[dict], config: Config) -> bool:
    return estimate_tokens(messages) >= int(config.context_token_limit * config.compact.auto_compact_threshold)


def should_collapse(messages: list[dict], config: Config) -> bool:
    return estimate_tokens(messages) >= int(config.context_token_limit * config.compact.context_collapse_threshold)


def should_snip(messages: list[dict], config: Config) -> bool:
    return estimate_tokens(messages) >= int(config.context_token_limit * config.compact.snip_threshold)


def needs_micro_compact(messages: list[dict], keep_recent: int = 6) -> bool:
    tool_count = sum(1 for m in messages if m.get("role") == "tool")
    return tool_count > keep_recent


def is_at_blocking_limit(messages: list[dict], config: Config) -> bool:
    return estimate_tokens(messages) >= int(config.context_token_limit * config.compact.blocking_limit)
