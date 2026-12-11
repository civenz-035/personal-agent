"""Central application settings sourced from environment variables."""
from dataclasses import dataclass
from functools import lru_cache
import os
from pathlib import Path
from typing import List, Optional


def _env_path(name: str, default: str) -> Path:
    """Resolve a path from env, expanding `$HOME`/`~` (systemd does not)."""
    raw = os.path.expandvars(os.path.expanduser(os.getenv(name, default)))
    return Path(raw).resolve()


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
    skills_dir: Path
    commands_dir: Path
    plugins_dir: Path
    mcp_servers_path: Path
    sessions_db_path: Path
    memory_db_path: Path
    approvals_db_path: Path
    traces_db_path: Path
    prompts_dir: Path
    channel_policies_path: Path
    api_auth_token: Optional[str] = None
    api_readonly_token: Optional[str] = None
    whatsapp_verify_token: Optional[str] = None
    whatsapp_access_token: Optional[str] = None
    whatsapp_phone_number_id: Optional[str] = None
    whatsapp_app_secret: Optional[str] = None
    whatsapp_api_version: str = "v21.0"
    whatsapp_allowed_senders: Optional[str] = None
    # Baileys WhatsApp Gateway
    baileys_gateway_url: Optional[str] = None
    baileys_gateway_token: Optional[str] = None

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
            workspace_root=_env_path("WORKSPACE_ROOT", "."),
            skills_dir=_env_path("SKILLS_DIR", "skills"),
            commands_dir=_env_path("COMMANDS_DIR", "data/commands"),
            plugins_dir=_env_path("PLUGINS_DIR", "plugins"),
            mcp_servers_path=Path(
                os.getenv("MCP_SERVERS_PATH", "data/mcp_servers.json")
            ),
            sessions_db_path=Path(
                os.getenv("SESSIONS_DB_PATH", "data/sessions.db")
            ),
            memory_db_path=Path(
                os.getenv("MEMORY_DB_PATH", "data/memory.db")
            ),
            approvals_db_path=Path(
                os.getenv("APPROVALS_DB_PATH", "data/approvals.db")
            ),
            traces_db_path=Path(os.getenv("TRACES_DB_PATH", "data/traces.db")),
            prompts_dir=Path(os.getenv("PROMPTS_DIR", "data/prompts")).resolve(),
            channel_policies_path=_env_path(
                "CHANNEL_POLICIES_PATH", "data/channel_policies.yaml"
            ),
            api_auth_token=os.getenv("PAR_API_TOKEN") or None,
            api_readonly_token=os.getenv("PAR_READONLY_TOKEN") or None,
            whatsapp_verify_token=os.getenv("WHATSAPP_VERIFY_TOKEN") or None,
            whatsapp_access_token=os.getenv("WHATSAPP_ACCESS_TOKEN") or None,
            whatsapp_phone_number_id=os.getenv("WHATSAPP_PHONE_NUMBER_ID") or None,
            whatsapp_app_secret=os.getenv("WHATSAPP_APP_SECRET") or None,
            whatsapp_api_version=os.getenv("WHATSAPP_API_VERSION", "v21.0"),
            whatsapp_allowed_senders=os.getenv("WHATSAPP_ALLOWED_SENDERS") or None,
            baileys_gateway_url=os.getenv("BAILEYS_GATEWAY_URL") or None,
            baileys_gateway_token=os.getenv("BAILEYS_GATEWAY_TOKEN") or None,
        )


@lru_cache(maxsize=1)
def get_settings() -> AppSettings:
    """Return the process-wide settings snapshot."""
    return AppSettings.from_env()


def validate_settings(settings: Optional[AppSettings] = None) -> AppSettings:
    """Validate critical runtime settings and ensure data directories exist."""
    cfg = settings or get_settings()
    if not (
        cfg.model_base_url.startswith("http://")
        or cfg.model_base_url.startswith("https://")
    ):
        raise ValueError(
            f"Invalid MODEL_BASE_URL '{cfg.model_base_url}': must start with http:// or https://"
        )
    if not (1 <= cfg.app_port <= 65535):
        raise ValueError(f"Invalid APP_PORT {cfg.app_port}: must be between 1 and 65535")
    if cfg.app_env.lower() == "production" and not cfg.api_auth_token:
        raise ValueError(
            "PAR_API_TOKEN must be set when APP_ENV=production."
        )
    for db_path in (
        cfg.sessions_db_path,
        cfg.memory_db_path,
        cfg.approvals_db_path,
        cfg.traces_db_path,
        cfg.mcp_servers_path,
    ):
        db_path.parent.mkdir(parents=True, exist_ok=True)
    return cfg
