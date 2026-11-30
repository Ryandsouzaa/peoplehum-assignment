"""Application settings, read once from environment variables.

Every setting has a safe default so the app starts from a fresh clone with no
.env file (NFR-6). A .env file in the project root is loaded if present.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent

load_dotenv(PROJECT_ROOT / ".env")


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


def _env_path(name: str, default: Path) -> Path:
    raw = os.getenv(name)
    if not raw:
        return default
    path = Path(raw)
    return path if path.is_absolute() else PROJECT_ROOT / path


@dataclass(frozen=True)
class Settings:
    # Model server (OpenAI-compatible chat completions API)
    llm_base_url: str
    llm_model: str
    llm_api_key: str
    llm_timeout_s: float
    turn_timeout_s: float
    llm_disable_thinking: bool
    mock_llm: bool

    # Files
    world_path: Path
    data_dir: Path
    log_dir: Path

    # Server
    host: str
    port: int

    @property
    def db_path(self) -> Path:
        return self.data_dir / "game.db"

    @property
    def turn_log_path(self) -> Path:
        return self.log_dir / "turns.jsonl"


def load_settings() -> Settings:
    return Settings(
        llm_base_url=os.getenv("LLM_BASE_URL", "http://localhost:11434/v1").rstrip("/"),
        llm_model=os.getenv("LLM_MODEL", "qwen3:4b"),
        llm_api_key=os.getenv("LLM_API_KEY", "none"),
        llm_timeout_s=_env_float("LLM_TIMEOUT_S", 20.0),
        turn_timeout_s=_env_float("TURN_TIMEOUT_S", 28.0),
        llm_disable_thinking=_env_bool("LLM_DISABLE_THINKING", True),
        mock_llm=_env_bool("MOCK_LLM", False),
        world_path=_env_path("WORLD_PATH", PROJECT_ROOT / "world.yaml"),
        data_dir=_env_path("DATA_DIR", PROJECT_ROOT / "data"),
        log_dir=_env_path("LOG_DIR", PROJECT_ROOT / "logs"),
        # 0.0.0.0 so the app is reachable when run inside a container.
        host=os.getenv("HOST", "0.0.0.0"),
        port=_env_int("PORT", 8000),
    )
