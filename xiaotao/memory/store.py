"""Persistent memory — the brain that makes Xiaotao 'know you'.

~/.xiaotao/memory/
  me.md         → personal profile, preferences, style
  projects/     → per-project conventions (keyed by git root hash)
  notes/        → ad-hoc notes saved during work
  sessions/     → saved conversation sessions for resume
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path

from ..config import get_data_dir


def _memory_dir() -> Path:
    d = get_data_dir() / "memory"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _project_key(project_root: str) -> str:
    return hashlib.sha256(project_root.encode()).hexdigest()[:12]


# ── Personal Memory ─────────────────────────────────────────────────────────

def get_personal_memory() -> str:
    path = _memory_dir() / "me.md"
    return path.read_text() if path.exists() else ""


def save_personal_memory(content: str) -> None:
    (_memory_dir() / "me.md").write_text(content)


# ── Project Memory ──────────────────────────────────────────────────────────

def get_project_memory(project_root: str) -> str:
    path = _memory_dir() / "projects" / f"{_project_key(project_root)}.md"
    return path.read_text() if path.exists() else ""


def save_project_memory(project_root: str, content: str) -> None:
    d = _memory_dir() / "projects"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{_project_key(project_root)}.md").write_text(content)


# ── Notes ───────────────────────────────────────────────────────────────────

def append_note(title: str, content: str) -> Path:
    d = _memory_dir() / "notes"
    d.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    slug = "".join(c if c.isalnum() else "-" for c in title.lower())[:40]
    path = d / f"{ts}-{slug}.md"
    path.write_text(f"# {title}\n\n{content}\n")
    return path


def list_notes(limit: int = 20) -> list[tuple[str, str]]:
    d = _memory_dir() / "notes"
    if not d.exists():
        return []
    files = sorted(d.glob("*.md"), reverse=True)[:limit]
    return [(f.name, f.read_text().split("\n", 1)[0].lstrip("# ").strip()) for f in files]


# ── Session Save/Resume ────────────────────────────────────────────────────

def save_session(session_id: str, messages: list[dict], metadata: dict | None = None) -> Path:
    d = _memory_dir() / "sessions"
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{session_id}.json"
    data = {
        "id": session_id,
        "saved_at": datetime.now().isoformat(),
        "messages": messages,
        "metadata": metadata or {},
    }
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    return path


def load_session(session_id: str) -> dict | None:
    path = _memory_dir() / "sessions" / f"{session_id}.json"
    if not path.exists():
        return None
    return json.loads(path.read_text())


def list_sessions(limit: int = 10) -> list[dict]:
    d = _memory_dir() / "sessions"
    if not d.exists():
        return []
    files = sorted(d.glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True)[:limit]
    result = []
    for f in files:
        try:
            data = json.loads(f.read_text())
            result.append({
                "id": data["id"],
                "saved_at": data.get("saved_at", ""),
                "turns": len([m for m in data["messages"] if m["role"] == "user"]),
            })
        except Exception:
            continue
    return result


# ── Assemble for Prompt ─────────────────────────────────────────────────────

def get_all_memory_for_prompt(project_root: str | None) -> str:
    parts: list[str] = []

    personal = get_personal_memory()
    if personal:
        parts.append(f"<personal_memory>\n{personal}\n</personal_memory>")

    if project_root:
        proj = get_project_memory(project_root)
        if proj:
            parts.append(f"<project_memory>\n{proj}\n</project_memory>")

    notes = list_notes(5)
    if notes:
        lines = "\n".join(f"- {name}: {title}" for name, title in notes)
        parts.append(f"<recent_notes>\n{lines}\n</recent_notes>")

    return "\n\n".join(parts)
