"""Auto-context collection — sense what the user is working on."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path


def _run(cmd: list[str], cwd: str | None = None) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=5, cwd=cwd)
        return r.stdout.strip()
    except Exception:
        return ""


def detect_git_root(cwd: str | None = None) -> str | None:
    root = _run(["git", "rev-parse", "--show-toplevel"], cwd=cwd)
    return root or None


def collect_git_context(cwd: str | None = None) -> dict[str, str]:
    root = detect_git_root(cwd)
    if not root:
        return {}
    ctx: dict[str, str] = {}
    for key, cmd in [
        ("git_branch", ["git", "branch", "--show-current"]),
        ("git_status", ["git", "status", "--short"]),
        ("git_recent_commits", ["git", "log", "--oneline", "-5"]),
        ("git_uncommitted", ["git", "diff", "--stat", "HEAD"]),
    ]:
        val = _run(cmd, cwd=root)
        if val:
            ctx[key] = val
    return ctx


def detect_project_type(root: str) -> list[str]:
    markers = {
        "pyproject.toml": "Python", "setup.py": "Python", "requirements.txt": "Python",
        "package.json": "Node.js", "Cargo.toml": "Rust", "go.mod": "Go",
        "pom.xml": "Java/Maven", "build.gradle": "Java/Gradle",
        "Makefile": "Make", "docker-compose.yml": "Docker Compose",
    }
    return [label for file, label in markers.items() if (Path(root) / file).exists()]


def collect_directory_overview(cwd: str) -> str:
    try:
        items = sorted(Path(cwd).iterdir())
        lines = []
        for item in items[:30]:
            if item.name.startswith(".") and item.name not in (".env", ".gitignore"):
                continue
            prefix = "dir" if item.is_dir() else "file"
            lines.append(f"  [{prefix}] {item.name}")
        return "\n".join(lines)
    except Exception:
        return ""


def build_system_context(cwd: str | None = None) -> str:
    cwd = cwd or os.getcwd()
    parts = [f"Working directory: {cwd}"]

    git_root = detect_git_root(cwd)
    if git_root:
        parts.append(f"Git root: {git_root}")
        git_ctx = collect_git_context(cwd)
        if git_ctx.get("git_branch"):
            parts.append(f"Branch: {git_ctx['git_branch']}")
        if git_ctx.get("git_status"):
            parts.append(f"Uncommitted files:\n{git_ctx['git_status']}")
        if git_ctx.get("git_recent_commits"):
            parts.append(f"Recent commits:\n{git_ctx['git_recent_commits']}")

    types = detect_project_type(git_root or cwd)
    if types:
        parts.append(f"Project type: {', '.join(types)}")

    tree = collect_directory_overview(cwd)
    if tree:
        parts.append(f"Directory:\n{tree}")

    return "\n".join(parts)
