"""Plugin system — load extensions from ~/.xiaotao/plugins/.

Learned from Claude Code's plugins/ and services/plugins/:
  Each plugin is a Python file that can:
  - Register new tools
  - Register new hooks
  - Register new slash commands
  - Provide system prompt additions

Plugin structure:
  ~/.xiaotao/plugins/
    my_plugin.py        # Single-file plugin
    my_package/         # Package plugin
      __init__.py
      plugin.json       # Plugin metadata

Plugin API:
  def register(ctx: PluginContext) -> None:
      ctx.add_tool(...)
      ctx.add_hook(...)
      ctx.add_command(...)
      ctx.add_system_prompt(...)
"""
from __future__ import annotations

import importlib.util
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..config import get_data_dir
from ..tools.registry import Tool, register as register_tool
from ..hooks.base import Hook, HookRegistry


@dataclass
class PluginInfo:
    name: str
    path: Path
    loaded: bool = False
    error: str = ""
    system_prompts: list[str] = field(default_factory=list)
    commands: dict[str, Callable] = field(default_factory=dict)


class PluginContext:
    """API passed to plugin register() functions."""

    def __init__(self, name: str, hook_registry: HookRegistry):
        self.name = name
        self._hook_registry = hook_registry
        self.system_prompts: list[str] = []
        self.commands: dict[str, Callable] = {}

    def add_tool(self, tool: Tool) -> None:
        register_tool(tool)

    def add_hook(self, hook: Hook) -> None:
        self._hook_registry.register(hook)

    def add_command(self, name: str, handler: Callable) -> None:
        self.commands[name] = handler

    def add_system_prompt(self, text: str) -> None:
        self.system_prompts.append(text)


class PluginLoader:
    """Load and manage plugins from the plugins directory."""

    def __init__(self, hook_registry: HookRegistry):
        self._hook_registry = hook_registry
        self._plugins: dict[str, PluginInfo] = {}

    def load_all(self) -> list[PluginInfo]:
        plugin_dir = get_data_dir() / "plugins"
        if not plugin_dir.exists():
            return []

        loaded = []

        for path in sorted(plugin_dir.iterdir()):
            if path.name.startswith(("_", ".")):
                continue

            if path.suffix == ".py":
                info = self._load_file(path)
            elif path.is_dir() and (path / "__init__.py").exists():
                info = self._load_package(path)
            else:
                continue

            self._plugins[info.name] = info
            loaded.append(info)

        return loaded

    def _load_file(self, path: Path) -> PluginInfo:
        name = path.stem
        info = PluginInfo(name=name, path=path)

        try:
            spec = importlib.util.spec_from_file_location(f"xiaotao_plugin_{name}", path)
            if not spec or not spec.loader:
                info.error = "Invalid module spec"
                return info

            module = importlib.util.module_from_spec(spec)
            sys.modules[f"xiaotao_plugin_{name}"] = module
            spec.loader.exec_module(module)

            if hasattr(module, "register"):
                ctx = PluginContext(name, self._hook_registry)
                module.register(ctx)
                info.system_prompts = ctx.system_prompts
                info.commands = ctx.commands
                info.loaded = True
            else:
                info.error = "No register() function"
        except Exception as e:
            info.error = f"{type(e).__name__}: {e}"

        return info

    def _load_package(self, path: Path) -> PluginInfo:
        return self._load_file(path / "__init__.py")

    def get_system_prompts(self) -> list[str]:
        prompts = []
        for plugin in self._plugins.values():
            if plugin.loaded:
                prompts.extend(plugin.system_prompts)
        return prompts

    def get_commands(self) -> dict[str, Callable]:
        commands = {}
        for plugin in self._plugins.values():
            if plugin.loaded:
                commands.update(plugin.commands)
        return commands

    def list_plugins(self) -> list[dict]:
        return [
            {
                "name": p.name,
                "path": str(p.path),
                "loaded": p.loaded,
                "error": p.error,
            }
            for p in self._plugins.values()
        ]
