"""Agent engine settings — environment variables with safe defaults.

Database settings reuse the same PG_* variables as main.py's _pg_connect(),
so the engine reads and writes the same ai_agents / agent_tasks / hil_queue /
agent_comms tables Mission Control already shows.
"""
from __future__ import annotations

import os
import shlex
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional


def _env(name: str, default: Optional[str] = None) -> Optional[str]:
    value = os.getenv(name)
    return value if value not in (None, "") else default


def _env_bool(name: str, default: bool = False) -> bool:
    value = _env(name)
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int) -> int:
    try:
        return int(_env(name, str(default)))
    except (TypeError, ValueError):
        return default


# Engine key -> name in public.ai_agents (matched case-insensitively).
DEFAULT_AGENT_NAMES: Dict[str, List[str]] = {
    "sarah": ["Sarah"],
    "quinn": ["Quinn"],
    "marcus": ["Marcus"],
    "maya": ["Maya"],
    "dev_etl": ["Dev (ETL)", "Dev ETL", "DevETL"],
    "monitor": ["Monitor Agent", "Monitor"],
    "test": ["Test Agent", "Test"],
    "dev": ["Dev Agent", "Dev"],
    "qa": ["QA Agent", "QA"],
    "sales": ["Sales Agent", "Sales"],
}


@dataclass
class Settings:
    # database (same as main.py _pg_connect)
    pg_host: str = "localhost"
    pg_port: int = 5433
    pg_db: str = "postgres"
    pg_user: str = "postgres"
    pg_password: str = ""

    # the engine calls AIBridge's own API for ETL work (Dev ETL)
    self_url: str = "http://127.0.0.1:8888"
    http_timeout_s: int = 900

    # LLM budget per task
    llm_max_calls_per_task: int = 6

    # Data Team
    max_rows: int = 200
    sql_timeout_s: int = 20
    sql_max_attempts: int = 3
    default_language: str = "English"

    # Dev Team
    repo_dir: str = ""
    test_cmd: List[str] = field(default_factory=list)
    test_timeout_s: int = 600
    dev_max_fixes: int = 3
    dev_allow_test_edits: bool = False
    worktree_dir: str = ""
    worktree_copy: List[str] = field(default_factory=lambda: [".env"])
    max_patch_lines: int = 300

    # scheduling
    monitor_interval_min: int = 0          # 0 = off
    dev_cycle_at: str = ""                 # "HH:MM" local time; "" = off
    tz_offset_min: int = 330               # IST

    # delivery
    owner_whatsapp: Optional[str] = None

    # misc
    enabled: bool = True
    agent_names: Dict[str, List[str]] = field(default_factory=lambda: dict(DEFAULT_AGENT_NAMES))

    @classmethod
    def from_env(cls) -> "Settings":
        backend_dir = Path(__file__).resolve().parent.parent
        repo_dir = _env("AGENT_REPO_DIR", str(backend_dir))
        test_cmd = _env("AGENT_TEST_CMD")
        return cls(
            pg_host=_env("PG_HOST", "localhost"),
            pg_port=_env_int("PG_PORT", 5433),
            pg_db=_env("PG_DB", "postgres"),
            pg_user=_env("PG_USER", "postgres"),
            pg_password=_env("PG_PASSWORD", "postgres123"),
            self_url=_env("AGENT_SELF_URL", "http://127.0.0.1:8888").rstrip("/"),
            http_timeout_s=_env_int("AGENT_HTTP_TIMEOUT_S", 900),
            llm_max_calls_per_task=_env_int("AGENT_LLM_MAX_CALLS_PER_TASK", 6),
            max_rows=_env_int("AGENT_MAX_ROWS", 200),
            sql_timeout_s=_env_int("AGENT_SQL_TIMEOUT_S", 20),
            sql_max_attempts=_env_int("AGENT_SQL_MAX_ATTEMPTS", 3),
            default_language=_env("AGENT_DEFAULT_LANGUAGE", "English"),
            repo_dir=repo_dir,
            test_cmd=(shlex.split(test_cmd) if test_cmd
                      else [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]),
            test_timeout_s=_env_int("AGENT_TEST_TIMEOUT_S", 600),
            dev_max_fixes=_env_int("AGENT_DEV_MAX_FIXES", 3),
            dev_allow_test_edits=_env_bool("AGENT_DEV_ALLOW_TEST_EDITS", False),
            worktree_dir=_env("AGENT_WORKTREE_DIR",
                              str(Path(repo_dir).resolve().parent.parent / ".aibridge_agent_worktrees")),
            worktree_copy=[s.strip() for s in _env("AGENT_WORKTREE_COPY", ".env").split(",") if s.strip()],
            max_patch_lines=_env_int("AGENT_MAX_PATCH_LINES", 300),
            monitor_interval_min=_env_int("AGENT_MONITOR_INTERVAL_MIN", 0),
            dev_cycle_at=_env("AGENT_DEV_CYCLE_AT", ""),
            tz_offset_min=_env_int("AGENT_TZ_OFFSET_MIN", 330),
            owner_whatsapp=_env("AGENT_OWNER_WHATSAPP"),
            enabled=_env_bool("AGENT_ENGINE_ENABLED", True),
        )


settings = Settings.from_env()


def reload_settings() -> Settings:
    fresh = Settings.from_env()
    settings.__dict__.update(fresh.__dict__)
    return settings
