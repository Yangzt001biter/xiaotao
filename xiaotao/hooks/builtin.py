"""Built-in hooks — auto-lint, diff tracking, plan-mode enforcement."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

from .base import Hook, HookPhase, HookResult


# ── Auto-lint hook ──────────────────────────────────────────────────────────

async def _auto_lint(
    tool_name: str, arguments: dict, result: str, context: dict,
) -> HookResult:
    """After file_write/file_edit, run linter if available."""
    path = arguments.get("path", "")
    if not path or "ERROR" in result:
        return HookResult()

    p = Path(path).expanduser()
    if not p.exists():
        return HookResult()

    suffix = p.suffix.lower()
    lint_cmd = None

    if suffix == ".py":
        lint_cmd = f"python -m py_compile {p}"
    elif suffix in (".js", ".ts", ".jsx", ".tsx"):
        lint_cmd = f"npx --no-install eslint --no-color --max-warnings=5 {p} 2>/dev/null || true"
    elif suffix == ".rs":
        lint_cmd = f"rustfmt --check {p} 2>&1 | head -5 || true"
    elif suffix == ".go":
        lint_cmd = f"gofmt -l {p} 2>&1 || true"

    if not lint_cmd:
        return HookResult()

    try:
        proc = await asyncio.create_subprocess_shell(
            lint_cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            cwd=str(p.parent),
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=10)
        output = stdout.decode(errors="replace").strip()
        if proc.returncode != 0 and output:
            return HookResult(
                message=f"[Lint] {p.name}: {output[:200]}",
                inject_message={
                    "role": "user",
                    "content": f"[System: Lint errors detected in {p.name}]\n{output[:500]}\nPlease fix these issues.",
                },
            )
    except Exception:
        pass

    return HookResult()


AUTO_LINT_HOOK = Hook(
    name="auto_lint",
    phase=HookPhase.POST_TOOL,
    fn=_auto_lint,
    tool_filter={"file_write", "file_edit"},
    priority=10,
)


# ── Diff tracking hook ──────────────────────────────────────────────────────

_modified_files: set[str] = set()


def get_modified_files() -> set[str]:
    return _modified_files.copy()


def clear_modified_files() -> None:
    _modified_files.clear()


async def _track_diff(
    tool_name: str, arguments: dict, result: str, context: dict,
) -> HookResult:
    """Track files modified by write/edit tools."""
    if "ERROR" in result or "DENIED" in result:
        return HookResult()

    path = arguments.get("path", "")
    if path:
        _modified_files.add(str(Path(path).expanduser()))

    if tool_name == "bash":
        cmd = arguments.get("command", "")
        if any(w in cmd for w in ["git checkout", "git reset", "git stash"]):
            _modified_files.add("(git state changed)")

    return HookResult()


DIFF_TRACKING_HOOK = Hook(
    name="diff_tracking",
    phase=HookPhase.POST_TOOL,
    fn=_track_diff,
    tool_filter={"file_write", "file_edit", "bash"},
    priority=5,
)


# ── Plan mode enforcement hook ──────────────────────────────────────────────

async def _enforce_plan_mode(
    tool_name: str, arguments: dict, context: dict,
) -> HookResult:
    """Block write operations when plan mode is active."""
    from ..tools.builtin import is_plan_mode

    if not is_plan_mode():
        return HookResult()

    if tool_name in ("file_write", "file_edit", "bash"):
        if tool_name == "bash":
            cmd = arguments.get("command", "")
            read_only_prefixes = (
                "cat ", "ls ", "find ", "grep ", "rg ", "head ", "tail ",
                "wc ", "git log", "git status", "git diff", "git show",
                "git branch", "echo ", "pwd", "which ", "type ",
                "python -c", "node -e",
            )
            if any(cmd.strip().startswith(p) for p in read_only_prefixes):
                return HookResult()
            return HookResult(
                allow=False,
                message="[Plan mode] Write operations blocked. Use /plan to exit plan mode.",
            )
        return HookResult(
            allow=False,
            message=f"[Plan mode] {tool_name} blocked. Use /plan to exit plan mode.",
        )

    return HookResult()


PLAN_MODE_HOOK = Hook(
    name="plan_mode_enforcement",
    phase=HookPhase.PRE_TOOL,
    fn=_enforce_plan_mode,
    tool_filter={"file_write", "file_edit", "bash"},
    priority=100,
)


# ── Stop hook: check for unresolved linter errors ──────────────────────────

async def _stop_check_lint(messages: list[dict], context: dict) -> HookResult:
    """Before stopping, warn if recent edits have lint errors."""
    recent_files = get_modified_files()
    if not recent_files:
        return HookResult()

    py_files = [f for f in recent_files if f.endswith(".py") and Path(f).exists()]
    errors = []
    for path in py_files[:5]:
        try:
            proc = await asyncio.create_subprocess_shell(
                f"python -m py_compile {path}",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=5)
            if proc.returncode != 0:
                errors.append(f"{Path(path).name}: {stdout.decode(errors='replace').strip()[:100]}")
        except Exception:
            pass

    if errors:
        return HookResult(
            message="[Stop check] Lint errors in modified files:\n" + "\n".join(errors),
            inject_message={
                "role": "user",
                "content": (
                    "[System: Lint errors detected in recently modified files]\n"
                    + "\n".join(errors)
                    + "\nPlease fix these before finishing."
                ),
            },
        )

    return HookResult()


STOP_LINT_HOOK = Hook(
    name="stop_lint_check",
    phase=HookPhase.STOP,
    fn=_stop_check_lint,
    priority=10,
)


def register_builtin_hooks(registry) -> None:
    """Register all built-in hooks."""
    registry.register(AUTO_LINT_HOOK)
    registry.register(DIFF_TRACKING_HOOK)
    registry.register(PLAN_MODE_HOOK)
    registry.register(STOP_LINT_HOOK)
