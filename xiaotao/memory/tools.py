"""Memory tools — let the agent read/write persistent memory."""
from __future__ import annotations

from ..tools.registry import Tool, ToolParam, register
from . import store


async def _memory_read(section: str, project_root: str = "") -> str:
    if section == "personal":
        return store.get_personal_memory() or "(no personal memory yet — use memory_write to set it)"
    if section == "project":
        if not project_root:
            return "ERROR: project_root required"
        return store.get_project_memory(project_root) or "(no project memory)"
    if section == "notes":
        notes = store.list_notes(20)
        return "\n".join(f"- {name}: {title}" for name, title in notes) if notes else "(no notes)"
    return f"ERROR: unknown section '{section}'"


async def _memory_write(section: str, content: str, project_root: str = "", title: str = "") -> str:
    if section == "personal":
        store.save_personal_memory(content)
        return "Personal memory updated."
    if section == "project":
        if not project_root:
            return "ERROR: project_root required"
        store.save_project_memory(project_root, content)
        return f"Project memory updated for {project_root}"
    if section == "notes":
        if not title:
            return "ERROR: title required for notes"
        path = store.append_note(title, content)
        return f"Note saved: {path}"
    return f"ERROR: unknown section '{section}'"


register(Tool(
    name="memory_read",
    description="Read persistent memory. Sections: personal (who the user is), project (current project), notes (ad-hoc).",
    params=[
        ToolParam("section", "string", "Memory section", enum=["personal", "project", "notes"]),
        ToolParam("project_root", "string", "Project root (for project section)", required=False),
    ],
    fn=_memory_read,
    is_read_only=True,
))

register(Tool(
    name="memory_write",
    description="Write to persistent memory. Use this to remember things about the user, project, or save notes.",
    params=[
        ToolParam("section", "string", "Memory section", enum=["personal", "project", "notes"]),
        ToolParam("content", "string", "Content to save"),
        ToolParam("project_root", "string", "Project root (for project section)", required=False),
        ToolParam("title", "string", "Note title (for notes section)", required=False),
    ],
    fn=_memory_write,
))
