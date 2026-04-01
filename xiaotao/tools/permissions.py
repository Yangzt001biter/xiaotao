"""Permission system — three-state (allow/deny/ask) with persistent rules.

Learned from Claude Code's 6-stage permission pipeline:
  1. Check deny rules (highest priority)
  2. Check allow rules
  3. Read-only tools auto-allow
  4. Pattern-based danger detection
  5. Ask user → offer to save rule

Reference: https://nangongwentian-fe.github.io/learn-claude-source/s03-permissions.html
"""
from __future__ import annotations

import json
from enum import Enum
from pathlib import Path

from rich.console import Console
from rich.prompt import Prompt

from ..config import Config, get_data_dir

console = Console()


class Decision(Enum):
    ALLOW = "allow"
    DENY = "deny"
    ASK = "ask"


# ── Persistent rules ────────────────────────────────────────────────────────

def _rules_path() -> Path:
    return get_data_dir() / "permissions.json"


def _load_rules() -> dict:
    path = _rules_path()
    if path.exists():
        return json.loads(path.read_text())
    return {"allow": [], "deny": []}


def _save_rules(rules: dict) -> None:
    path = _rules_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rules, indent=2))


def _matches_rule(tool_name: str, arguments: dict, rule: str) -> bool:
    """Check if a tool call matches a rule like 'bash(npm *)' or 'file_read'."""
    if "(" not in rule:
        return tool_name == rule

    rule_tool, pattern = rule.split("(", 1)
    pattern = pattern.rstrip(")")

    if tool_name != rule_tool:
        return False

    # Get the primary argument to match against
    primary = _get_primary_arg(tool_name, arguments)
    if not primary:
        return False

    if pattern == "*":
        return True
    if pattern.endswith("*"):
        return primary.startswith(pattern[:-1])
    return primary == pattern


def _get_primary_arg(tool_name: str, arguments: dict) -> str:
    """Get the primary argument for rule matching."""
    if tool_name == "bash":
        return arguments.get("command", "")
    if tool_name in ("file_read", "file_write", "file_edit"):
        return arguments.get("path", "")
    if tool_name == "grep":
        return arguments.get("pattern", "")
    return str(next(iter(arguments.values()), ""))


# ── Core permission check ───────────────────────────────────────────────────

DANGER_PATTERNS = [
    ("rm ", "Delete files"), ("rm\t", "Delete files"), ("rmdir", "Remove directory"),
    ("mv ", "Move/rename files"),
    ("> /dev/", "Write to device"), ("mkfs", "Format filesystem"), ("dd if=", "Raw disk write"),
    ("chmod 777", "Open permissions"), ("chmod -R", "Recursive permission change"),
    ("git push --force", "Force push"), ("git push -f", "Force push"),
    ("git reset --hard", "Hard reset"),
    ("DROP TABLE", "Drop table"), ("DROP DATABASE", "Drop database"), ("TRUNCATE", "Truncate table"),
    ("kill -9", "Force kill"), ("killall", "Kill all"), ("pkill", "Pattern kill"),
    ("sudo ", "Superuser"), ("su ", "Switch user"),
]


def check_permission(
    tool_name: str,
    arguments: dict,
    config: Config,
    is_read_only: bool = False,
) -> bool:
    """Three-state permission check: allow / deny / ask.

    Order (deny wins over allow):
    1. Deny rules → block
    2. Allow rules → pass
    3. Read-only → auto pass
    4. Danger pattern detection → ask
    5. Default: allow (non-dangerous tools)
    """
    rules = _load_rules()

    # Stage 1: Deny rules (highest priority)
    for rule in rules.get("deny", []):
        if _matches_rule(tool_name, arguments, rule):
            console.print(f"  [red]✗ Blocked by rule: {rule}[/]")
            return False

    # Stage 2: Allow rules
    for rule in rules.get("allow", []):
        if _matches_rule(tool_name, arguments, rule):
            return True

    # Stage 3: Read-only auto-allow
    if is_read_only and config.permissions.auto_approve_read_only:
        return True

    # Stage 4: Pattern-based danger detection
    danger = _detect_danger(tool_name, arguments)
    if not danger:
        return True

    # Stage 5: Ask user
    return _ask_user(tool_name, arguments, danger)


def _detect_danger(tool_name: str, arguments: dict) -> str | None:
    if tool_name == "bash":
        cmd = arguments.get("command", "")
        for pattern, desc in DANGER_PATTERNS:
            if pattern in cmd:
                return f"{desc} ({pattern.strip()})"

    if tool_name in ("file_write", "file_edit"):
        path = arguments.get("path", "")
        for dp in ["/etc/", "/boot/", "/sys/", "/proc/", "/dev/"]:
            if path.startswith(dp):
                return f"System path: {path}"

    return None


def _ask_user(tool_name: str, arguments: dict, danger: str) -> bool:
    """Ask user with options: allow once / always allow / deny / always deny."""
    console.print()
    console.print(f"  [red bold]⚠ {danger}[/]")
    console.print(f"  [dim]Tool: {tool_name}[/]")
    primary = _get_primary_arg(tool_name, arguments)
    if primary:
        display = primary[:120] + "..." if len(primary) > 120 else primary
        console.print(f"  [dim]{display}[/]")
    console.print()

    choice = Prompt.ask(
        "  [yellow]Permission?[/]",
        choices=["y", "n", "a", "d"],
        default="n",
    )

    if choice == "y":
        return True

    if choice == "n":
        return False

    if choice == "a":
        # Always allow — save rule
        rule = _suggest_rule(tool_name, arguments)
        rules = _load_rules()
        if rule not in rules["allow"]:
            rules["allow"].append(rule)
            _save_rules(rules)
            console.print(f"  [success]Saved allow rule: {rule}[/]")
        return True

    if choice == "d":
        # Always deny — save rule
        rule = _suggest_rule(tool_name, arguments)
        rules = _load_rules()
        if rule not in rules["deny"]:
            rules["deny"].append(rule)
            _save_rules(rules)
            console.print(f"  [info]Saved deny rule: {rule}[/]")
        return False

    return False


def _suggest_rule(tool_name: str, arguments: dict) -> str:
    """Suggest a rule based on the current tool call."""
    primary = _get_primary_arg(tool_name, arguments)
    if not primary:
        return tool_name

    if tool_name == "bash":
        # Suggest pattern from first word: "npm test" → "bash(npm *)"
        first_word = primary.split()[0] if primary.split() else primary
        return f"bash({first_word} *)"

    if tool_name in ("file_write", "file_edit"):
        # Suggest directory pattern: "/home/yzt/project/src/foo.py" → "file_write(src/*)"
        parts = primary.rsplit("/", 1)
        if len(parts) == 2:
            return f"{tool_name}({parts[0]}/*)"

    return f"{tool_name}({primary})"
