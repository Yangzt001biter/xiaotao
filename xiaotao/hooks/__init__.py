"""Hook system — pre/post tool execution hooks.

Learned from Claude Code's hooks/ directory (87 files):
  - Pre-tool hooks: permission checks, plan-mode enforcement
  - Post-tool hooks: auto-lint, diff detection, file change tracking
  - Stop hooks: verify completion, prevent premature exit
"""
from .base import HookRegistry, Hook, HookPhase, HookResult

__all__ = ["HookRegistry", "Hook", "HookPhase", "HookResult"]
