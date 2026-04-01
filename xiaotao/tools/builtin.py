"""Built-in tools — bash, file ops, grep, glob, web search."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

from .registry import Tool, ToolParam, register


# ── Bash ────────────────────────────────────────────────────────────────────

async def _bash(command: str, working_directory: str = "") -> str:
    cwd = working_directory or os.getcwd()
    try:
        proc = await asyncio.create_subprocess_shell(
            command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            cwd=cwd,
            env={**os.environ, "TERM": "dumb"},
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=120)
        text = stdout.decode(errors="replace")
        MAX = 30_000
        if len(text) > MAX:
            text = text[:MAX] + f"\n... (truncated, {len(text)} chars total)"
        return f"exit code: {proc.returncode}\n{text}"
    except asyncio.TimeoutError:
        proc.kill()
        return "ERROR: command timed out after 120s"
    except Exception as e:
        return f"ERROR: {e}"

register(Tool(
    name="bash",
    description="Run a shell command. Use for git, builds, tests, system commands.",
    params=[
        ToolParam("command", "string", "The shell command to execute"),
        ToolParam("working_directory", "string", "Working directory (default: cwd)", required=False),
    ],
    fn=_bash,
    needs_permission=True,
))


# ── File Read ───────────────────────────────────────────────────────────────

async def _file_read(path: str, offset: int = 0, limit: int = 0) -> str:
    try:
        p = Path(path).expanduser()
        if not p.exists():
            return f"ERROR: file not found: {path}"
        if p.stat().st_size > 2_000_000:
            return f"ERROR: file too large ({p.stat().st_size} bytes)"
        text = p.read_text(errors="replace")
        lines = text.splitlines(keepends=True)
        if offset or limit:
            start = max(0, offset - 1) if offset > 0 else max(0, len(lines) + offset)
            end = start + limit if limit else len(lines)
            lines = lines[start:end]
        numbered = [f"{i + (offset or 1):>6}|{line}" for i, line in enumerate(lines)]
        return "".join(numbered) or "(empty file)"
    except Exception as e:
        return f"ERROR: {e}"

register(Tool(
    name="file_read",
    description="Read a file with line numbers.",
    params=[
        ToolParam("path", "string", "Absolute or relative file path"),
        ToolParam("offset", "integer", "Start line (1-indexed)", required=False),
        ToolParam("limit", "integer", "Max lines to read", required=False),
    ],
    fn=_file_read,
    is_read_only=True,
))


# ── File Write ──────────────────────────────────────────────────────────────

async def _file_write(path: str, content: str) -> str:
    try:
        p = Path(path).expanduser()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
        lines = content.count("\n") + (0 if content.endswith("\n") else 1)
        return f"Wrote {lines} lines to {p}"
    except Exception as e:
        return f"ERROR: {e}"

register(Tool(
    name="file_write",
    description="Create or overwrite a file.",
    params=[
        ToolParam("path", "string", "File path"),
        ToolParam("content", "string", "Full content to write"),
    ],
    fn=_file_write,
    needs_permission=True,
))


# ── File Edit ───────────────────────────────────────────────────────────────

async def _file_edit(path: str, old_string: str, new_string: str) -> str:
    try:
        p = Path(path).expanduser()
        if not p.exists():
            return f"ERROR: file not found: {path}"
        text = p.read_text()
        count = text.count(old_string)
        if count == 0:
            return "ERROR: old_string not found in file"
        if count > 1:
            return f"ERROR: old_string found {count} times — must be unique"
        text = text.replace(old_string, new_string, 1)
        p.write_text(text)
        return f"Replaced 1 occurrence in {p}"
    except Exception as e:
        return f"ERROR: {e}"

register(Tool(
    name="file_edit",
    description="Replace a unique string in a file.",
    params=[
        ToolParam("path", "string", "File path"),
        ToolParam("old_string", "string", "Exact text to find (must be unique)"),
        ToolParam("new_string", "string", "Replacement text"),
    ],
    fn=_file_edit,
    needs_permission=True,
))


# ── Grep ────────────────────────────────────────────────────────────────────

async def _grep(pattern: str, path: str = ".", include: str = "") -> str:
    cmd = ["rg", "--no-heading", "--line-number", "--color=never", "-m", "50"]
    if include:
        cmd += ["--glob", include]
    cmd += [pattern, path]
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=30)
        return stdout.decode(errors="replace").strip() or "(no matches)"
    except FileNotFoundError:
        return "ERROR: ripgrep (rg) not installed"
    except Exception as e:
        return f"ERROR: {e}"

register(Tool(
    name="grep",
    description="Search file contents with regex (ripgrep).",
    params=[
        ToolParam("pattern", "string", "Regex pattern"),
        ToolParam("path", "string", "Directory or file to search", required=False),
        ToolParam("include", "string", "Glob filter (e.g. '*.py')", required=False),
    ],
    fn=_grep,
    is_read_only=True,
))


# ── Glob ────────────────────────────────────────────────────────────────────

async def _glob(pattern: str, path: str = ".") -> str:
    try:
        matches = sorted(Path(path).expanduser().glob(pattern))[:100]
        return "\n".join(str(m) for m in matches) if matches else "(no matches)"
    except Exception as e:
        return f"ERROR: {e}"

register(Tool(
    name="glob",
    description="Find files matching a glob pattern.",
    params=[
        ToolParam("pattern", "string", "Glob pattern (e.g. '**/*.py')"),
        ToolParam("path", "string", "Base directory", required=False),
    ],
    fn=_glob,
    is_read_only=True,
))


# ── Web Search (DuckDuckGo) ────────────────────────────────────────────────

async def _web_search(query: str, max_results: int = 5) -> str:
    try:
        from duckduckgo_search import DDGS
        with DDGS() as ddgs:
            results = list(ddgs.text(query, max_results=max_results))
        if not results:
            return "(no results)"
        lines = []
        for r in results:
            lines.append(f"**{r['title']}**\n{r['href']}\n{r['body']}\n")
        return "\n".join(lines)
    except ImportError:
        return "ERROR: duckduckgo-search not installed"
    except Exception as e:
        return f"ERROR: {e}"

register(Tool(
    name="web_search",
    description="Search the web via DuckDuckGo. Use for real-time info, docs, etc.",
    params=[
        ToolParam("query", "string", "Search query"),
        ToolParam("max_results", "integer", "Max results (default 5)", required=False),
    ],
    fn=_web_search,
    is_read_only=True,
))


# ── Plan (read-only thinking mode) ─────────────────────────────────────────

_plan_mode = False

async def _plan_toggle(enabled: bool = True) -> str:
    global _plan_mode
    _plan_mode = enabled
    if enabled:
        return "Plan mode ON. I will only analyze and suggest — no file modifications until you say so."
    return "Plan mode OFF. Normal operation resumed."

def is_plan_mode() -> bool:
    return _plan_mode

register(Tool(
    name="plan_mode",
    description="Toggle plan mode. When ON, only analyze and suggest changes — don't modify files.",
    params=[
        ToolParam("enabled", "boolean", "true to enter plan mode, false to exit"),
    ],
    fn=_plan_toggle,
))


# ── Web Fetch ──────────────────────────────────────────────────────────────

async def _web_fetch(url: str, max_chars: int = 20000) -> str:
    """Fetch a URL and return readable text content."""
    try:
        import urllib.request
        import html.parser

        class _TextExtractor(html.parser.HTMLParser):
            def __init__(self):
                super().__init__()
                self.text_parts: list[str] = []
                self._skip = False
                self._skip_tags = {"script", "style", "noscript", "svg", "path"}

            def handle_starttag(self, tag, attrs):
                if tag in self._skip_tags:
                    self._skip = True

            def handle_endtag(self, tag):
                if tag in self._skip_tags:
                    self._skip = False
                if tag in ("p", "div", "br", "h1", "h2", "h3", "h4", "li", "tr"):
                    self.text_parts.append("\n")

            def handle_data(self, data):
                if not self._skip:
                    self.text_parts.append(data)

        req = urllib.request.Request(url, headers={"User-Agent": "Xiaotao/0.3 (CLI)"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read(500_000).decode(errors="replace")

        parser = _TextExtractor()
        parser.feed(raw)
        text = "".join(parser.text_parts)

        import re
        text = re.sub(r"\n{3,}", "\n\n", text).strip()

        if len(text) > max_chars:
            text = text[:max_chars] + f"\n... [truncated, {len(text)} chars total]"

        return text or "(no text content extracted)"
    except Exception as e:
        return f"ERROR: {e}"

register(Tool(
    name="web_fetch",
    description="Fetch a URL and return its text content. Use for reading docs, APIs, etc.",
    params=[
        ToolParam("url", "string", "The URL to fetch"),
        ToolParam("max_chars", "integer", "Max characters to return (default 20000)", required=False),
    ],
    fn=_web_fetch,
    is_read_only=True,
))


# ── Todo ───────────────────────────────────────────────────────────────────

_todo_items: list[dict] = []


async def _todo_write(todos: str) -> str:
    """Write/update a structured TODO list. JSON array of {id, content, status}."""
    global _todo_items
    try:
        items = json.loads(todos)
        if not isinstance(items, list):
            return "ERROR: todos must be a JSON array"
        _todo_items = items
        lines = []
        for item in items:
            status_icon = {"pending": "○", "in_progress": "◉", "completed": "✓", "cancelled": "✗"}.get(
                item.get("status", "pending"), "?"
            )
            lines.append(f"  {status_icon} [{item.get('id', '?')}] {item.get('content', '')}")
        return "TODO list updated:\n" + "\n".join(lines)
    except json.JSONDecodeError as e:
        return f"ERROR: invalid JSON: {e}"


async def _todo_read() -> str:
    if not _todo_items:
        return "(no TODO items)"
    lines = []
    for item in _todo_items:
        status_icon = {"pending": "○", "in_progress": "◉", "completed": "✓", "cancelled": "✗"}.get(
            item.get("status", "pending"), "?"
        )
        lines.append(f"  {status_icon} [{item.get('id', '?')}] {item.get('content', '')}")
    return "\n".join(lines)


register(Tool(
    name="todo_write",
    description="Create or update a structured TODO list for tracking progress. Pass a JSON array of {id, content, status} objects. Status: pending|in_progress|completed|cancelled.",
    params=[
        ToolParam("todos", "string", "JSON array of TODO items: [{id, content, status}]"),
    ],
    fn=_todo_write,
))

register(Tool(
    name="todo_read",
    description="Read the current TODO list.",
    params=[],
    fn=_todo_read,
    is_read_only=True,
))


# ── Sleep ──────────────────────────────────────────────────────────────────

async def _sleep(seconds: int = 5, reason: str = "") -> str:
    """Wait for a specified duration. Used for polling or rate limiting."""
    seconds = min(seconds, 60)
    await asyncio.sleep(seconds)
    return f"Waited {seconds}s" + (f" ({reason})" if reason else "")

register(Tool(
    name="sleep",
    description="Wait for a specified number of seconds (max 60). Use for polling or waiting for processes.",
    params=[
        ToolParam("seconds", "integer", "Seconds to wait (max 60)"),
        ToolParam("reason", "string", "Why waiting (for logging)", required=False),
    ],
    fn=_sleep,
    is_read_only=True,
))


# ── REPL (Python) ─────────────────────────────────────────────────────────

async def _python_repl(code: str) -> str:
    """Execute Python code and return the output."""
    try:
        proc = await asyncio.create_subprocess_exec(
            "python3", "-c", code,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=30)
        text = stdout.decode(errors="replace")
        if len(text) > 10_000:
            text = text[:10_000] + "\n... (truncated)"
        return f"exit code: {proc.returncode}\n{text}"
    except asyncio.TimeoutError:
        return "ERROR: Python execution timed out after 30s"
    except Exception as e:
        return f"ERROR: {e}"

register(Tool(
    name="python_repl",
    description="Execute Python code and return stdout/stderr. Use for calculations, data processing, quick scripts.",
    params=[
        ToolParam("code", "string", "Python code to execute"),
    ],
    fn=_python_repl,
    needs_permission=True,
))


# ── Notebook Edit ──────────────────────────────────────────────────────────

async def _notebook_edit(
    path: str,
    cell_index: int,
    new_source: str,
    cell_type: str = "code",
    insert: bool = False,
) -> str:
    """Edit or insert a cell in a Jupyter notebook."""
    try:
        p = Path(path).expanduser()
        if not p.exists():
            return f"ERROR: notebook not found: {path}"

        nb = json.loads(p.read_text())

        cell = {
            "cell_type": cell_type,
            "metadata": {},
            "source": new_source.splitlines(True),
        }
        if cell_type == "code":
            cell["execution_count"] = None
            cell["outputs"] = []

        if insert:
            if cell_index < 0 or cell_index > len(nb["cells"]):
                cell_index = len(nb["cells"])
            nb["cells"].insert(cell_index, cell)
            action = "Inserted"
        else:
            if cell_index < 0 or cell_index >= len(nb["cells"]):
                return f"ERROR: cell_index {cell_index} out of range (0-{len(nb['cells'])-1})"
            nb["cells"][cell_index] = cell
            action = "Updated"

        p.write_text(json.dumps(nb, indent=1, ensure_ascii=False))
        return f"{action} cell {cell_index} in {p}"
    except Exception as e:
        return f"ERROR: {e}"

register(Tool(
    name="notebook_edit",
    description="Edit or insert a cell in a Jupyter notebook (.ipynb).",
    params=[
        ToolParam("path", "string", "Path to the .ipynb file"),
        ToolParam("cell_index", "integer", "Cell index (0-based)"),
        ToolParam("new_source", "string", "New cell source code"),
        ToolParam("cell_type", "string", "Cell type: code or markdown", required=False),
        ToolParam("insert", "boolean", "If true, insert new cell at index instead of replacing", required=False),
    ],
    fn=_notebook_edit,
    needs_permission=True,
))
