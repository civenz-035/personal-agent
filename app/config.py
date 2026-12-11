"""Central application settings sourced from environment variables."""
from dataclasses import dataclass
from functools import lru_cache
import os
from pathlib import Path
from typing import Optional


@dataclass(frozen=True)
class AppSettings:
    app_name: str
    app_env: str
    app_host: str
    app_port: int
    model_base_url: str
    model_api_key: Optional[str]
    model_name: str
    model_timeout_sec: float
    workspace_root: Path
    sessions_db_path: Path
    approvals_db_path: Path
    traces_db_path: Path
    api_auth_token: Optional[str] = None
    api_readonly_token: Optional[str] = None

    @classmethod
    def from_env(cls) -> "AppSettings":
        """Build settings from the current process environment."""
        return cls(
            app_name=os.getenv("APP_NAME", "Personal Agent Runtime"),
            app_env=os.getenv("APP_ENV", "development"),
            app_host=os.getenv("APP_HOST", "127.0.0.1"),
            app_port=int(os.getenv("APP_PORT", "8000")),
            model_base_url=(
                os.getenv("BEDROCK_PROXY_URL")
                or os.getenv("MODEL_BASE_URL")
                or "http://100.119.5.0:4098"
            ).rstrip("/"),
            model_api_key=os.getenv("MODEL_API_KEY") or None,
            model_name=os.getenv("MODEL_NAME", "deepseek.v3.1"),
            model_timeout_sec=float(os.getenv("MODEL_TIMEOUT_SEC", "300")),
            workspace_root=Path(os.getenv("WORKSPACE_ROOT", ".")).resolve(),
            sessions_db_path=Path(
                os.getenv("SESSIONS_DB_PATH", "data/sessions.db")
            ),
            approvals_db_path=Path(
                os.getenv("APPROVALS_DB_PATH", "data/approvals.db")
            ),
            traces_db_path=Path(os.getenv("TRACES_DB_PATH", "data/traces.db")),
            api_auth_token=os.getenv("PAR_API_TOKEN") or None,
            api_readonly_token=os.getenv("PAR_READONLY_TOKEN") or None,
        )


@lru_cache(maxsize=1)
def get_settings() -> AppSettings:
    """Return the process-wide settings snapshot."""
    return AppSettings.from_env()
