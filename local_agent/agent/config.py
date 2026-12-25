from __future__ import annotations

import json
import os
from pathlib import Path
from pydantic import BaseModel, Field


def default_config_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".config")
    return Path(base) / "HermesLocalAgent" / "config.json"


class AgentConfig(BaseModel):
    backend_ws_url: str = "ws://localhost:8000/ws/agent"
    token: str = ""
    agent_name: str = "Windows Workstation"
    authorized_folders: list[str] = Field(default_factory=list)


def load_config(path: Path | None = None) -> AgentConfig:
    target = path or default_config_path()
    if not target.exists():
        return AgentConfig()
    data = json.loads(target.read_text(encoding="utf-8"))
    return AgentConfig.model_validate(data)


def save_config(cfg: AgentConfig, path: Path | None = None) -> Path:
    target = path or default_config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(cfg.model_dump_json(indent=2), encoding="utf-8")
    return target
