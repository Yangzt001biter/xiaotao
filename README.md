# Xiaotao (小涛)

Full Claude Code architecture in a personal AI CLI — learns you, remembers you, works for you.

## All Claude Code Subsystems

| # | Subsystem | Source | Xiaotao |
|---|-----------|--------|---------|
| 1 | Explicit State Machine | `query.ts` State + transition | `engine.py` LoopState + TransitionReason |
| 2 | Streaming Tool Execution | `StreamingToolExecutor.ts` | `StreamingToolExecutor` — tools start during stream |
| 3 | Five-Layer Compaction | `services/compact/` 11 files | `compact.py` — budget→snip→micro→collapse→auto |
| 4 | Max Output Recovery | `query.ts` escalate + resume | Escalate 16k→64k, then auto-resume ×3 |
| 5 | Model Fallback | `FallbackTriggeredError` | 429/503 → auto-switch to fallback model |
| 6 | Memory Prefetch | `startRelevantMemoryPrefetch` | `asyncio.create_task` parallel prefetch |
| 7 | Tool Use Summary | `generateToolUseSummary` | Fast model summary, concurrent with next turn |
| 8 | Abort/Interrupt | `AbortController` hierarchy | `AbortController` + orphan tool_result cleanup |
| 9 | Attachment System | `getAttachmentMessages` | File changes + task notifications injected |
| 10 | Transition Tracking | state.transition.reason | Full audit trail: `/transitions` |
| 11 | Hook System | `hooks/` 87 files | Pre/post tool hooks: auto-lint, diff tracking, plan enforcement |
| 12 | Coordinator Mode | `coordinatorMode.ts` | Prompt-driven multi-agent orchestration |
| 13 | Task System | `tasks/` 6 types | Background shell & agent tasks |
| 14 | Plugin System | `services/plugins/` | `~/.xiaotao/plugins/` — tools, hooks, prompts |
| 15 | MCP Integration | `services/mcp/` 12K lines | Basic MCP stdio client for external tools |
| 16 | Slash Commands | `commands/` 101 commands | /commit /diff /review /doctor /branch /pr + 20 more |
| 17 | Tools | 40 tools | bash, file_read/write/edit, grep, glob, web_search, web_fetch, todo, sleep, python_repl, notebook_edit, subagent, skill, task_create/list/get/stop, memory_read/write, plan_mode |

## Install

```bash
cd mycli
pip install -e .
xiaotao init
```

## API Keys

```bash
export OPENAI_API_KEY=sk-...
# or
export GEMINI_API_KEY=...
```

## Usage

```bash
xiaotao                          # Interactive REPL
xiaotao --coordinator            # Multi-agent coordinator mode
xiaotao -p "explain this repo"   # One-shot prompt
xiaotao -m gemini/gemini-2.5-flash
xiaotao -r 20260331-143000       # Resume session
xiaotao stats                    # Show configuration
xiaotao doctor                   # Check installation
```

## 30+ Slash Commands

**General**: `/model` `/models` `/fallback` `/cost` `/reset` `/quit`

**Memory & Sessions**: `/memory` `/save` `/resume` `/sessions`

**Modes**: `/plan` `/coordinator`

**Development**: `/commit` `/diff` `/branch` `/review` `/doctor` `/pr` `/files`

**Context**: `/context` `/compact` `/transitions` `/export`

**Extensions**: `/skills` `/plugins` `/hooks` `/tasks` `/mcp`

## Architecture

```
xiaotao/
├── engine.py          # Core query loop — all subsystems integrated
├── compact.py         # Five-layer compaction pipeline
├── coordinator.py     # Coordinator mode (multi-agent orchestration)
├── config.py          # Config with all subsystem settings
├── cli.py             # REPL + 30 slash commands + streaming UI
├── hooks/
│   ├── base.py        # Hook registry (pre/post tool, stop)
│   └── builtin.py     # Auto-lint, diff tracking, plan enforcement
├── tasks/
│   └── manager.py     # Background task manager (shell + agent)
├── plugins/
│   └── loader.py      # Plugin loader from ~/.xiaotao/plugins/
├── mcp/
│   └── client.py      # MCP stdio client for external tool servers
├── tools/
│   ├── registry.py    # Tool registration + concurrency safety
│   ├── builtin.py     # 17 built-in tools
│   └── permissions.py # Three-state permission system
├── memory/
│   ├── store.py       # Persistent memory (personal, project, notes, sessions)
│   └── tools.py       # memory_read / memory_write
└── context/
    └── collector.py   # Auto-detect git, project type, directory
```

## Plugin Development

Create `~/.xiaotao/plugins/my_plugin.py`:

```python
from xiaotao.tools.registry import Tool, ToolParam
from xiaotao.hooks.base import Hook, HookPhase, HookResult

def register(ctx):
    # Add a custom tool
    ctx.add_tool(Tool(
        name="my_tool",
        description="My custom tool",
        params=[ToolParam("input", "string", "Input data")],
        fn=my_tool_fn,
    ))

    # Add system prompt context
    ctx.add_system_prompt("User prefers TypeScript over JavaScript.")
```

## MCP Configuration

In `~/.xiaotao/config.yaml`:

```yaml
mcp_servers:
  - name: my-server
    command: node
    args: ["/path/to/server.js"]
```
