"""Background task system — shell tasks, agent tasks, scheduled tasks.

Learned from Claude Code's tasks/ directory:
  - LocalShellTask: background shell commands
  - LocalAgentTask: background agent sessions
  - DreamTask: periodic background analysis
  - RemoteAgentTask: remote agent sessions
"""
from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Callable, Awaitable


class TaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    KILLED = "killed"


class TaskType(str, Enum):
    SHELL = "shell"
    AGENT = "agent"


@dataclass
class Task:
    id: str
    type: TaskType
    description: str
    status: TaskStatus = TaskStatus.PENDING
    created_at: str = field(default_factory=lambda: datetime.now().isoformat())
    completed_at: str | None = None
    result: str = ""
    error: str = ""
    _process: Any = field(default=None, repr=False)
    _task: Any = field(default=None, repr=False)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "type": self.type.value,
            "description": self.description,
            "status": self.status.value,
            "created_at": self.created_at,
            "completed_at": self.completed_at,
            "result": self.result[:500] if self.result else "",
            "error": self.error[:200] if self.error else "",
        }


class TaskManager:
    """Manage background tasks — shell commands and agent sessions."""

    def __init__(self) -> None:
        self._tasks: dict[str, Task] = {}
        self._on_complete: Callable[[Task], None] | None = None

    def set_on_complete(self, callback: Callable[[Task], None]) -> None:
        self._on_complete = callback

    async def create_shell_task(
        self,
        command: str,
        description: str = "",
        cwd: str | None = None,
    ) -> Task:
        """Run a shell command in the background."""
        task_id = f"task-{uuid.uuid4().hex[:8]}"
        task = Task(
            id=task_id,
            type=TaskType.SHELL,
            description=description or command[:60],
        )
        self._tasks[task_id] = task
        task.status = TaskStatus.RUNNING
        task._task = asyncio.create_task(self._run_shell(task, command, cwd))
        return task

    async def _run_shell(self, task: Task, command: str, cwd: str | None) -> None:
        import os
        try:
            proc = await asyncio.create_subprocess_shell(
                command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                cwd=cwd or os.getcwd(),
            )
            task._process = proc
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=300)
            task.result = stdout.decode(errors="replace")
            task.status = TaskStatus.COMPLETED
            task.completed_at = datetime.now().isoformat()
        except asyncio.TimeoutError:
            task.error = "Timed out after 300s"
            task.status = TaskStatus.FAILED
            task.completed_at = datetime.now().isoformat()
            if task._process:
                task._process.kill()
        except Exception as e:
            task.error = str(e)
            task.status = TaskStatus.FAILED
            task.completed_at = datetime.now().isoformat()

        if self._on_complete:
            self._on_complete(task)

    async def create_agent_task(
        self,
        prompt: str,
        description: str,
        run_fn: Callable[[str, str], Awaitable[str]],
    ) -> Task:
        """Run an agent session in the background."""
        task_id = f"task-{uuid.uuid4().hex[:8]}"
        task = Task(
            id=task_id,
            type=TaskType.AGENT,
            description=description,
        )
        self._tasks[task_id] = task
        task.status = TaskStatus.RUNNING
        task._task = asyncio.create_task(self._run_agent(task, prompt, description, run_fn))
        return task

    async def _run_agent(
        self, task: Task, prompt: str, description: str,
        run_fn: Callable[[str, str], Awaitable[str]],
    ) -> None:
        try:
            result = await run_fn(prompt, description)
            task.result = result
            task.status = TaskStatus.COMPLETED
            task.completed_at = datetime.now().isoformat()
        except Exception as e:
            task.error = str(e)
            task.status = TaskStatus.FAILED
            task.completed_at = datetime.now().isoformat()

        if self._on_complete:
            self._on_complete(task)

    def get_task(self, task_id: str) -> Task | None:
        return self._tasks.get(task_id)

    def list_tasks(self, status: TaskStatus | None = None) -> list[Task]:
        tasks = list(self._tasks.values())
        if status:
            tasks = [t for t in tasks if t.status == status]
        return sorted(tasks, key=lambda t: t.created_at, reverse=True)

    async def stop_task(self, task_id: str) -> bool:
        task = self._tasks.get(task_id)
        if not task:
            return False
        if task.status != TaskStatus.RUNNING:
            return False

        if task._process:
            task._process.kill()
        if task._task and not task._task.done():
            task._task.cancel()

        task.status = TaskStatus.KILLED
        task.completed_at = datetime.now().isoformat()
        return True

    def get_notifications(self) -> list[Task]:
        """Get completed tasks that haven't been reported yet."""
        completed = [
            t for t in self._tasks.values()
            if t.status in (TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.KILLED)
            and not getattr(t, "_notified", False)
        ]
        for t in completed:
            t._notified = True  # type: ignore
        return completed
