"""Xiaotao CLI — full Claude Code feature set: REPL, slash commands, streaming UI."""
from __future__ import annotations

import asyncio
import json
import sys

import click
from prompt_toolkit import PromptSession
from prompt_toolkit.history import FileHistory
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from rich.theme import Theme

from .config import Config, get_data_dir
from .engine import Engine, Transition, TransitionReason

# Register all tools on import
from .tools import builtin as _builtin  # noqa: F401
from .memory import tools as _memtools  # noqa: F401

THEME = Theme({
    "info": "cyan",
    "success": "green",
    "warning": "yellow",
    "error": "red bold",
    "tool": "dim cyan",
    "stream": "white",
    "transition": "dim magenta",
    "task": "dim yellow",
})

console = Console(theme=THEME)


def _print_banner(config: Config, coordinator: bool = False) -> None:
    console.print()
    mode = " [bold magenta](Coordinator)[/]" if coordinator else ""
    console.print(Panel(
        Text.assemble(
            ("Xiaotao", "bold cyan"),
            (" (小涛)", "white"),
            (f"{' Coordinator' if coordinator else ''}", "magenta"),
            (" — your personal AI assistant\n", "white"),
            (f"model: {config.model.default}", "dim"),
            ("  |  fallback: ", "dim"),
            (config.model.fallback, "dim"),
            ("\n", ""),
            ("/help", "dim cyan"),
            (" for commands  |  ", "dim"),
            ("Ctrl+C", "dim cyan"),
            (" to interrupt  |  ", "dim"),
            ("Ctrl+D", "dim cyan"),
            (" to exit", "dim"),
        ),
        border_style="magenta" if coordinator else "cyan",
        padding=(0, 2),
    ))
    console.print()


# ── Slash commands ──────────────────────────────────────────────────────────

def _handle_slash(cmd: str, engine: Engine, config: Config, loop: asyncio.AbstractEventLoop) -> bool:
    """Handle /commands. Returns True if handled."""
    parts = cmd.strip().split(None, 1)
    command = parts[0].lower()
    arg = parts[1] if len(parts) > 1 else ""

    # ── Help ──
    if command in ("/help", "/h"):
        console.print(Panel(
            "[bold]General[/]\n"
            "  [cyan]/model[/] <name>         Switch model\n"
            "  [cyan]/models[/]               List available models\n"
            "  [cyan]/fallback[/] <name>      Set fallback model\n"
            "  [cyan]/cost[/]                 Token usage & stats\n"
            "  [cyan]/reset[/]                Clear conversation\n"
            "  [cyan]/quit[/]                 Exit\n"
            "\n[bold]Memory & Sessions[/]\n"
            "  [cyan]/memory[/]               Show personal memory\n"
            "  [cyan]/save[/]                 Save session\n"
            "  [cyan]/resume[/] <id>          Resume session\n"
            "  [cyan]/sessions[/]             List saved sessions\n"
            "\n[bold]Modes[/]\n"
            "  [cyan]/plan[/]                 Toggle plan mode\n"
            "  [cyan]/coordinator[/]          Toggle coordinator mode\n"
            "\n[bold]Development[/]\n"
            "  [cyan]/commit[/]               Smart git commit\n"
            "  [cyan]/diff[/]                 Show git diff\n"
            "  [cyan]/branch[/]               Show/create branches\n"
            "  [cyan]/review[/]               Code review recent changes\n"
            "  [cyan]/doctor[/]               Diagnose project issues\n"
            "  [cyan]/pr[/] <title>           Create pull request\n"
            "  [cyan]/files[/]                List modified files this session\n"
            "\n[bold]Context[/]\n"
            "  [cyan]/context[/]              Show current context\n"
            "  [cyan]/compact[/]              Force compaction\n"
            "  [cyan]/transitions[/]          State transition history\n"
            "  [cyan]/export[/]               Export conversation to file\n"
            "\n[bold]Extensions[/]\n"
            "  [cyan]/skills[/]               List skill templates\n"
            "  [cyan]/plugins[/]              List loaded plugins\n"
            "  [cyan]/hooks[/]                List active hooks\n"
            "  [cyan]/tasks[/]                List background tasks\n"
            "  [cyan]/mcp[/]                  MCP server status\n",
            title="[bold]Commands[/]",
            border_style="cyan",
        ))
        return True

    # ── Model ──
    if command == "/model":
        if arg:
            config.model.default = arg
            console.print(f"  [success]Switched to {arg}[/]")
        else:
            console.print(f"  Current: [cyan]{config.model.default}[/]")
        return True

    if command == "/models":
        for m in config.model.available:
            marker = " [cyan]← active[/]" if m == config.model.default else ""
            console.print(f"  {m}{marker}")
        return True

    if command == "/fallback":
        if arg:
            config.model.fallback = arg
            console.print(f"  [success]Fallback: {arg}[/]")
        else:
            console.print(f"  Fallback: [cyan]{config.model.fallback}[/]")
        return True

    # ── Memory ──
    if command == "/memory":
        from .memory.store import get_personal_memory, get_project_memory
        from .context.collector import detect_git_root
        mem = get_personal_memory()
        if mem:
            console.print(Panel(Markdown(mem), title="Personal Memory", border_style="cyan"))
        else:
            console.print("  [dim]No personal memory yet.[/]")
        git_root = detect_git_root(engine.cwd)
        if git_root:
            proj = get_project_memory(git_root)
            if proj:
                console.print(Panel(Markdown(proj), title=f"Project: {git_root}", border_style="green"))
        return True

    # ── Sessions ──
    if command == "/save":
        sid = engine.save()
        console.print(f"  [success]Session saved: {sid}[/]")
        return True

    if command == "/resume":
        if not arg:
            from .memory.store import list_sessions
            for s in list_sessions():
                console.print(f"  [cyan]{s['id']}[/]  {s['turns']} turns  {s['saved_at']}")
            return True
        if engine.resume(arg):
            console.print(f"  [success]Resumed session {arg}[/]")
        else:
            console.print(f"  [error]Session {arg} not found[/]")
        return True

    if command == "/sessions":
        from .memory.store import list_sessions
        for s in list_sessions():
            console.print(f"  [cyan]{s['id']}[/]  {s['turns']} turns  {s['saved_at']}")
        return True

    # ── Modes ──
    if command == "/plan":
        from .tools.builtin import _plan_mode, _plan_toggle
        new_mode = not _plan_mode
        loop.run_until_complete(_plan_toggle(new_mode))
        console.print(f"  [info]Plan mode {'ON' if new_mode else 'OFF'}[/]")
        return True

    if command == "/coordinator":
        engine.coordinator_mode = not engine.coordinator_mode
        mode = "ON" if engine.coordinator_mode else "OFF"
        console.print(f"  [info]Coordinator mode {mode}[/]")
        if engine.coordinator_mode:
            console.print("  [dim]I'll now plan and delegate to parallel workers.[/]")
        return True

    # ── Development shortcuts (dispatched as prompts to the agent) ──
    if command == "/commit":
        msg = arg or ""
        prompt = (
            "Run `git diff --staged` to see what's staged. If nothing staged, "
            "run `git status` and `git diff` to see all changes. Then write a "
            "concise conventional commit message and execute the commit."
            + (f" Commit message hint: {msg}" if msg else "")
        )
        loop.run_until_complete(_run_query(engine, prompt))
        return True

    if command == "/diff":
        prompt = "Run `git diff` and `git diff --staged` and show me a summary of all changes."
        loop.run_until_complete(_run_query(engine, prompt))
        return True

    if command == "/branch":
        if arg:
            prompt = f"Create and switch to a new git branch named '{arg}' from the current branch."
        else:
            prompt = "Show me all git branches with `git branch -a` and which one is current."
        loop.run_until_complete(_run_query(engine, prompt))
        return True

    if command == "/review":
        target = arg or "recent changes"
        prompt = (
            f"Do a thorough code review of {target}. Check for: bugs, security issues, "
            "performance problems, code style. Be specific with file paths and line numbers."
        )
        loop.run_until_complete(_run_query(engine, prompt))
        return True

    if command == "/doctor":
        prompt = (
            "Diagnose this project: 1) Check if dependencies are installed, "
            "2) Look for common config issues, 3) Try a build/lint/test if applicable, "
            "4) Report any problems found. Be thorough."
        )
        loop.run_until_complete(_run_query(engine, prompt))
        return True

    if command == "/pr":
        title = arg or ""
        prompt = (
            "Create a pull request: 1) Run git log and git diff against main, "
            "2) Write a PR title and description summarizing all changes, "
            "3) Push the branch and create the PR with `gh pr create`."
            + (f" PR title: {title}" if title else "")
        )
        loop.run_until_complete(_run_query(engine, prompt))
        return True

    if command == "/files":
        from .hooks.builtin import get_modified_files
        files = get_modified_files()
        if files:
            console.print("  [bold]Modified files this session:[/]")
            for f in sorted(files):
                console.print(f"    [cyan]{f}[/]")
        else:
            console.print("  [dim]No files modified this session.[/]")
        return True

    # ── Context ──
    if command == "/context":
        from .context.collector import build_system_context
        from .compact import estimate_tokens
        ctx = build_system_context(engine.cwd)
        tokens = estimate_tokens(engine.messages)
        limit = config.context_token_limit
        pct = tokens / limit * 100
        console.print(Panel(ctx, title="System Context", border_style="cyan"))
        bar_len = 30
        filled = int(bar_len * min(pct, 100) / 100)
        bar = "█" * filled + "░" * (bar_len - filled)
        color = "green" if pct < 60 else "yellow" if pct < 80 else "red"
        console.print(f"  Token usage: [{color}]{bar}[/] {tokens:,} / {limit:,} ({pct:.0f}%)")
        return True

    if command == "/compact":
        from .compact import auto_compact
        console.print("  [info]Compacting...[/]")
        engine.messages, summary = loop.run_until_complete(
            auto_compact(engine.messages, config.model.fast, config)
        )
        console.print(f"  [success]Compacted. {len(summary)} chars summary, {len(engine.messages)} messages.[/]")
        return True

    if command == "/reset":
        engine.reset()
        from .hooks.builtin import clear_modified_files
        clear_modified_files()
        console.print("  [success]Conversation reset.[/]")
        return True

    if command == "/cost":
        stats = engine.get_stats()
        table = Table(show_header=False, border_style="dim")
        table.add_column("Key", style="cyan")
        table.add_column("Value")
        table.add_row("Turns", str(stats["turns"]))
        table.add_row("Input tokens", f"~{stats['input_tokens']:,}")
        table.add_row("Output tokens", f"~{stats['output_tokens']:,}")
        table.add_row("Messages", str(stats["messages"]))
        table.add_row("Coordinator", "ON" if stats["coordinator_mode"] else "OFF")
        table.add_row("Hooks", str(len(stats["hooks"])))
        table.add_row("Plugins", str(len(stats["plugins"])))
        table.add_row("Tasks", str(stats["tasks"]))
        table.add_row("Transitions", str(len(stats["transitions"])))
        reasons = {}
        for t in stats["transitions"]:
            r = t["reason"]
            reasons[r] = reasons.get(r, 0) + 1
        if reasons:
            table.add_row("Breakdown", ", ".join(f"{k}: {v}" for k, v in sorted(reasons.items())))
        console.print(table)
        return True

    if command == "/transitions":
        stats = engine.get_stats()
        transitions = stats["transitions"]
        if not transitions:
            console.print("  [dim]No transitions yet.[/]")
        else:
            for i, t in enumerate(transitions[-30:], 1):
                detail = f" ({t['detail']})" if t.get("detail") else ""
                console.print(f"  [transition]{i}. {t['reason']}{detail}[/]")
        return True

    if command == "/export":
        import json as _json
        path = get_data_dir() / "exports" / f"{engine.session_id}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_json.dumps(engine.messages, ensure_ascii=False, indent=2))
        console.print(f"  [success]Exported to {path}[/]")
        return True

    # ── Extensions ──
    if command == "/skills":
        skill_dir = get_data_dir() / "skills"
        if not skill_dir.exists() or not list(skill_dir.glob("*.md")):
            console.print("  [dim]No skills. Create ~/.xiaotao/skills/<name>.md[/]")
        else:
            for f in sorted(skill_dir.glob("*.md")):
                first = f.read_text().split("\n", 1)[0].lstrip("# ").strip()
                console.print(f"  [cyan]{f.stem}[/]: {first}")
        return True

    if command == "/plugins":
        plugins = engine.plugins.list_plugins()
        if not plugins:
            console.print("  [dim]No plugins. Create ~/.xiaotao/plugins/<name>.py[/]")
        else:
            for p in plugins:
                status = "[success]loaded[/]" if p["loaded"] else f"[error]{p['error']}[/]"
                console.print(f"  [cyan]{p['name']}[/]: {status}")
        return True

    if command == "/hooks":
        hooks = engine.hooks.list_hooks()
        if not hooks:
            console.print("  [dim]No hooks registered.[/]")
        else:
            for h in hooks:
                tools = h["tools"] if isinstance(h["tools"], str) else ", ".join(h["tools"])
                console.print(f"  [cyan]{h['name']}[/] ({h['phase']}) → {tools}")
        return True

    if command == "/tasks":
        tasks = engine.tasks.list_tasks()
        if not tasks:
            console.print("  [dim]No background tasks.[/]")
        else:
            for t in tasks:
                icon = {"pending": "○", "running": "◉", "completed": "✓", "failed": "✗", "killed": "⊘"}.get(
                    t.status.value, "?"
                )
                console.print(f"  {icon} [cyan]{t.id}[/] {t.description} [{t.status.value}]")
        return True

    if command == "/mcp":
        if not engine._mcp_client:
            console.print("  [dim]No MCP servers connected. Configure in ~/.xiaotao/config.yaml[/]")
        else:
            servers = engine.mcp_client.list_servers()
            if not servers:
                console.print("  [dim]No MCP servers.[/]")
            else:
                for s in servers:
                    status = "[success]connected[/]" if s["connected"] else "[error]disconnected[/]"
                    console.print(f"  [cyan]{s['name']}[/]: {status} ({s['tools']} tools)")
        return True

    if command in ("/quit", "/q", "/exit"):
        raise SystemExit(0)

    return False


# ── Query runner ────────────────────────────────────────────────────────────

async def _run_query(engine: Engine, user_input: str) -> None:
    """Run a query with streaming output, tool display, and transition tracking."""
    streamed_text: list[str] = []
    has_streamed = False

    def on_token(token: str) -> None:
        nonlocal has_streamed
        if not has_streamed:
            console.print()
            has_streamed = True
        print(token, end="", flush=True)
        streamed_text.append(token)

    def on_tool_start(name: str, args: str) -> None:
        try:
            parsed = json.loads(args)
            summary = ", ".join(f"{k}={repr(v)[:50]}" for k, v in list(parsed.items())[:3])
        except Exception:
            summary = args[:80]
        console.print(f"  [tool]▸ {name}[/]([dim]{summary}[/])")

    def on_tool_end(tool_call_id: str, content: str) -> None:
        preview = content.split("\n")[0][:120]
        if content.startswith("ERROR") or content.startswith("DENIED") or content.startswith("BLOCKED"):
            console.print(f"    [error]{preview}[/]")
        else:
            console.print(f"    [dim]{preview}[/]")

    def on_compact(reason: str) -> None:
        console.print(f"  [warning]⟳ Compacting ({reason})...[/]")

    def on_transition(t: Transition) -> None:
        if t.reason == TransitionReason.MODEL_FALLBACK:
            console.print(f"  [warning]⚡ Model fallback: {t.detail}[/]")
        elif t.reason == TransitionReason.MAX_OUTPUT_ESCALATE:
            console.print(f"  [warning]⇑ Output limit escalated: {t.detail}[/]")
        elif t.reason == TransitionReason.MAX_OUTPUT_RECOVERY:
            console.print(f"  [warning]↻ Resuming truncated output ({t.detail})...[/]")

    final_text = ""
    async for turn in engine.query(
        user_input,
        on_token=on_token,
        on_tool_start=on_tool_start,
        on_tool_end=on_tool_end,
        on_compact=on_compact,
        on_transition=on_transition,
    ):
        if turn.compacted:
            continue
        if turn.text and not turn.tool_calls:
            final_text = turn.text

    if has_streamed:
        print()
    elif final_text:
        console.print()
        console.print(Markdown(final_text))

    console.print()


# ── REPL ────────────────────────────────────────────────────────────────────

def _repl(config: Config, cwd: str | None, initial_prompt: str | None, coordinator: bool = False) -> None:
    engine = Engine(config=config, cwd=cwd, coordinator_mode=coordinator)
    _print_banner(config, coordinator)

    history_file = get_data_dir() / "history"
    history_file.parent.mkdir(parents=True, exist_ok=True)
    session: PromptSession = PromptSession(
        history=FileHistory(str(history_file)),
    )

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    if initial_prompt:
        console.print(f"[bold]> {initial_prompt}[/]")
        loop.run_until_complete(_run_query(engine, initial_prompt))

    while True:
        try:
            prefix = "⚙ " if engine.coordinator_mode else ""
            user_input = session.prompt(
                [("class:prompt", f"{prefix}› ")],
                style=_prompt_style(),
            ).strip()
        except (EOFError, KeyboardInterrupt):
            console.print("\n[dim]Bye![/]")
            break

        if not user_input:
            continue

        if user_input.startswith("/"):
            if _handle_slash(user_input, engine, config, loop):
                continue

        try:
            loop.run_until_complete(_run_query(engine, user_input))
        except KeyboardInterrupt:
            engine.abort_controller.abort("user_interrupt")
            console.print("\n[warning]Interrupted. Context preserved.[/]")
            continue


def _prompt_style():
    from prompt_toolkit.styles import Style
    return Style.from_dict({"prompt": "cyan bold"})


# ── Click CLI ───────────────────────────────────────────────────────────────

@click.group(invoke_without_command=True)
@click.option("-m", "--model", default=None, help="Model to use")
@click.option("-d", "--dir", "cwd", default=None, help="Working directory")
@click.option("-p", "--prompt", "prompt", default=None, help="One-shot prompt")
@click.option("-r", "--resume", "resume_id", default=None, help="Resume session")
@click.option("--coordinator", is_flag=True, help="Start in coordinator mode")
@click.pass_context
def main(ctx, model, cwd, prompt, resume_id, coordinator):
    """Xiaotao (小涛) — your personal AI coding assistant."""
    if ctx.invoked_subcommand is not None:
        return

    config = Config.load()
    if model:
        config.model.default = model

    if resume_id:
        engine = Engine(config=config, cwd=cwd, coordinator_mode=coordinator)
        if engine.resume(resume_id):
            console.print(f"[success]Resumed session {resume_id}[/]")
        else:
            console.print(f"[error]Session {resume_id} not found[/]")
            return

    _repl(config, cwd, prompt, coordinator)


@main.command("init")
def cmd_init():
    """Set up Xiaotao (create config and memory directories)."""
    data_dir = get_data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)

    config = Config()
    config.save()

    for subdir in [
        "memory", "memory/projects", "memory/notes", "memory/sessions",
        "skills", "plugins", "exports",
    ]:
        (data_dir / subdir).mkdir(parents=True, exist_ok=True)

    me_file = data_dir / "memory" / "me.md"
    if not me_file.exists():
        me_file.write_text(
            "# About Me\n\n"
            "<!-- Edit this to tell Xiaotao about yourself -->\n\n"
            "## Preferences\n\n## Tech Stack\n\n## Coding Style\n\n"
        )

    for name, content in [
        ("review", "# Code Review\n\nReview the code at $ARGUMENTS. Check for:\n1. Bugs and logic errors\n2. Security issues\n3. Performance\n4. Code style\n\nBe specific: cite file paths and line numbers.\n"),
        ("commit", "# Smart Commit\n\n1. Run `git diff --staged`\n2. If nothing staged, `git diff` and `git status`\n3. Write concise conventional commit message\n4. Execute the commit\n"),
        ("test", "# Write Tests\n\nWrite comprehensive tests for $ARGUMENTS:\n1. Read the source code\n2. Identify edge cases\n3. Write test file with good coverage\n4. Run the tests to verify\n"),
        ("refactor", "# Refactor\n\nRefactor $ARGUMENTS:\n1. Read current code\n2. Identify issues (duplication, complexity, naming)\n3. Plan improvements\n4. Implement changes\n5. Verify nothing broke\n"),
    ]:
        path = data_dir / "skills" / f"{name}.md"
        if not path.exists():
            path.write_text(content)

    # Example plugin
    example_plugin = data_dir / "plugins" / "example_plugin.py.disabled"
    if not example_plugin.exists():
        example_plugin.write_text(
            '"""Example Xiaotao plugin."""\n\n'
            "def register(ctx):\n"
            '    """Called when the plugin loads."""\n'
            '    ctx.add_system_prompt("This user prefers concise responses.")\n'
            "    # ctx.add_tool(Tool(...))\n"
            "    # ctx.add_hook(Hook(...))\n"
        )

    console.print(f"[success]Initialized Xiaotao at {data_dir}[/]")
    console.print(f"  Config:   {data_dir / 'config.yaml'}")
    console.print(f"  Memory:   {me_file}")
    console.print(f"  Skills:   {data_dir / 'skills/'}")
    console.print(f"  Plugins:  {data_dir / 'plugins/'}")
    console.print()
    console.print("[dim]1. Edit ~/.xiaotao/memory/me.md[/]")
    console.print("[dim]2. Set API keys: export OPENAI_API_KEY=... or GEMINI_API_KEY=...[/]")
    console.print("[dim]3. Run: xiaotao[/]")
    console.print("[dim]4. Or: xiaotao --coordinator (for multi-agent mode)[/]")


@main.command("model")
@click.argument("model_name", required=False)
def cmd_model(model_name):
    """Show or switch the default model."""
    config = Config.load()
    if model_name:
        config.model.default = model_name
        config.save()
        console.print(f"[success]Default model: {model_name}[/]")
    else:
        for m in config.model.available:
            marker = " [cyan]← active[/]" if m == config.model.default else ""
            console.print(f"  {m}{marker}")


@main.command("stats")
def cmd_stats():
    """Show configuration and system info."""
    config = Config.load()
    table = Table(title="Xiaotao Configuration", border_style="cyan")
    table.add_column("Setting", style="cyan")
    table.add_column("Value")
    table.add_row("Default model", config.model.default)
    table.add_row("Fast model", config.model.fast)
    table.add_row("Fallback model", config.model.fallback)
    table.add_row("Max turns", str(config.max_turns))
    table.add_row("Context limit", f"{config.context_token_limit:,} tokens")
    table.add_row("Max output tokens", str(config.max_output_tokens))
    table.add_row("Recovery limit", str(config.max_output_tokens_recovery_limit))
    table.add_row("Tool concurrency", str(config.max_tool_concurrency))
    table.add_row("Compact thresholds", f"snip={config.compact.snip_threshold:.0%} → collapse={config.compact.context_collapse_threshold:.0%} → auto={config.compact.auto_compact_threshold:.0%} → block={config.compact.blocking_limit:.0%}")
    table.add_row("Data dir", str(get_data_dir()))
    console.print(table)


@main.command("doctor")
def cmd_doctor():
    """Check Xiaotao installation and environment."""
    import shutil
    console.print("[bold]Xiaotao Doctor[/]\n")

    # Config
    config = Config.load()
    console.print(f"  [success]✓[/] Config loaded (model: {config.model.default})")

    # Data dir
    data_dir = get_data_dir()
    if data_dir.exists():
        console.print(f"  [success]✓[/] Data dir: {data_dir}")
    else:
        console.print(f"  [error]✗[/] Data dir missing: {data_dir}. Run: xiaotao init")

    # API keys
    import os
    for key in ["OPENAI_API_KEY", "GEMINI_API_KEY", "ANTHROPIC_API_KEY"]:
        if os.environ.get(key):
            console.print(f"  [success]✓[/] {key} is set")
        else:
            console.print(f"  [dim]○[/] {key} not set")

    # Tools
    for tool, cmd in [("ripgrep", "rg"), ("git", "git"), ("python", "python3"), ("node", "node")]:
        if shutil.which(cmd):
            console.print(f"  [success]✓[/] {tool} ({cmd})")
        else:
            console.print(f"  [warning]○[/] {tool} not found")

    # Memory
    me_file = data_dir / "memory" / "me.md"
    if me_file.exists() and me_file.stat().st_size > 100:
        console.print(f"  [success]✓[/] Personal memory configured")
    else:
        console.print(f"  [dim]○[/] Personal memory empty — edit ~/.xiaotao/memory/me.md")

    # Skills
    skills = list((data_dir / "skills").glob("*.md")) if (data_dir / "skills").exists() else []
    console.print(f"  [success]✓[/] {len(skills)} skills available")

    # Plugins
    plugins = list((data_dir / "plugins").glob("*.py")) if (data_dir / "plugins").exists() else []
    console.print(f"  [success]✓[/] {len(plugins)} plugins found")


if __name__ == "__main__":
    main()
