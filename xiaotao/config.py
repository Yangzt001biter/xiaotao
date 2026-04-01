"""Configuration management — API keys, model preferences, paths."""
from __future__ import annotations

import os
from pathlib import Path

import yaml
from pydantic import BaseModel, Field


def get_data_dir() -> Path:
    return Path(os.environ.get("XIAOTAO_HOME", Path.home() / ".xiaotao"))


class ModelConfig(BaseModel):
    default: str = "gemini/gemini-2.5-flash"
    fast: str = "gemini/gemini-2.5-flash"
    fallback: str = "gemini/gemini-2.0-flash"
    api_base: str = ""
    api_key: str = ""
    available: list[str] = Field(default_factory=lambda: [
        "gemini/gemini-2.5-flash",
        "gemini/gemini-2.5-pro",
        "gemini/gemini-2.0-flash",
        "gpt-4o",
        "gpt-4o-mini",
    ])


class PermissionConfig(BaseModel):
    dangerous_patterns: list[str] = Field(default_factory=lambda: [
        "rm ", "rm\t", "rmdir", "unlink",
        "mv ", "mv\t",
        "> /dev/", "mkfs", "dd if=",
        "chmod 777", "chmod -R",
        "git push --force", "git push -f", "git reset --hard",
        "DROP TABLE", "DROP DATABASE", "TRUNCATE",
        "kill -9", "killall", "pkill",
        "sudo ", "su ",
        ":(){:|:&};:",
    ])
    auto_approve_read_only: bool = True


class CompactConfig(BaseModel):
    """Five-layer compaction pipeline thresholds (learned from Claude Code)."""
    tool_result_max_chars: int = 20_000
    snip_threshold: float = 0.60
    micro_keep_recent: int = 6
    context_collapse_threshold: float = 0.70
    auto_compact_threshold: float = 0.80
    blocking_limit: float = 0.95


class MCPServerConfig(BaseModel):
    name: str = ""
    command: str = ""
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)


class Config(BaseModel):
    model: ModelConfig = Field(default_factory=ModelConfig)
    permissions: PermissionConfig = Field(default_factory=PermissionConfig)
    compact: CompactConfig = Field(default_factory=CompactConfig)
    mcp_servers: list[MCPServerConfig] = Field(default_factory=list)
    max_turns: int = 80
    max_tool_concurrency: int = 8
    context_token_limit: int = 128_000
    compact_threshold: float = 0.75  # legacy compat
    max_output_tokens: int = 16_384
    max_output_tokens_recovery_limit: int = 3
    language: str = "zh"

    @classmethod
    def load(cls) -> Config:
        path = get_data_dir() / "config.yaml"
        if path.exists():
            with open(path) as f:
                return cls.model_validate(yaml.safe_load(f) or {})
        return cls()

    def save(self) -> None:
        path = get_data_dir() / "config.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w") as f:
            yaml.dump(self.model_dump(), f, allow_unicode=True, sort_keys=False)
