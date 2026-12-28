from __future__ import annotations

import os
from pathlib import Path
from typing import Literal, Optional

from pydantic import Field, PositiveInt, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BASE_DIR.parent
MAX_RUN_TIMEOUT_SECONDS = 3600
DEFAULT_CODEX_MODEL = "uih-oa-6.3"


def _resolve_env_file() -> str:
    """Single source of truth at repository root (.env, or ENV_FILE=.env.dev/.env.prod)."""
    raw = os.getenv("ENV_FILE", "").strip()
    if raw:
        p = Path(raw)
        return str(p if p.is_absolute() else (REPO_ROOT / p))
    return str(REPO_ROOT / ".env")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_resolve_env_file(),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Application
    app_name: str = "AI 交互原型工作台"
    app_env: str = "development"
    host: str = "0.0.0.0"
    port: int = 8000
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173,http://localhost:8000,http://127.0.0.1:8000"

    # Optional harness telemetry
    langfuse_enabled: bool = False
    langfuse_host: str = ""
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_queue_maxsize: int = Field(default=1024, ge=16, le=65536)
    langfuse_flush_timeout_seconds: float = Field(default=2.0, ge=0.1, le=30.0)

    # Security & JWT
    jwt_secret: str = "ai-proto-workbench-internal-secret-key-change-in-prod-2026"
    jwt_algorithm: str = "HS256"
    jwt_expire_hours: int = 24 * 7
    cookie_name: str = "proto_session"
    cookie_secure: bool = False

    # LDAP Configuration (supports AD two-step Search+Bind + built-in intranet demo/mock LDAP)
    ldap_mode: Literal["mock", "ldap", "hybrid"] = "mock"
    auth_ldap_enabled: bool = False
    auth_ldap_server_uri: str = ""
    auth_ldap_bind_dn: str = ""
    auth_ldap_bind_password: str = ""
    auth_ldap_user_search_base: str = ""
    auth_ldap_user_search_filter: str = "(sAMAccountName={username})"
    auth_ldap_attr_display_name: str = "displayName"
    ldap_server: str = ""
    ldap_port: int = 389
    ldap_use_ssl: bool = False
    ldap_base_dn: str = "dc=company,dc=internal"
    ldap_user_dn_template: str = "uid={username},ou=users,dc=company,dc=internal"
    # Mock LDAP directory: username:password:display_name comma-separated
    mock_ldap_users: str = (
        "zhangsan:123456:张三 (产品经理),"
        "lisi:123456:李四 (交互设计师),"
        "wangwu:123456:王五 (前端架构师),"
        "admin:admin123:系统管理员"
    )

    # Database: PostgreSQL in Docker Compose OR local SSD SQLite WAL (NEVER on NAS!)
    database_url: str = f"sqlite+aiosqlite:///{(BASE_DIR / 'local_ssd_data' / 'workbench.db').as_posix()}"

    # Storage Separation (Local SSD fixed workdir vs NAS persistent snapshots & immutable assets)
    storage_work_dir: str = str((BASE_DIR / "local_ssd_data" / "work").resolve())
    storage_nas_dir: str = str((BASE_DIR / "nas_storage" / "ai_prototype").resolve())
    cc_home_root: str = str((BASE_DIR / "local_ssd_data" / "cc_home").resolve())
    plugins_dir: str = str((BASE_DIR.parent / "plugins").resolve())

    # Codex CLI (configured via root .env)
    protoforge_runner_engine: Literal["auto", "codex_cli"] = Field(
        default="codex_cli",
        validation_alias="PROTOFORGE_RUNNER_ENGINE",
    )
    codex_model_id: str = Field(
        default=DEFAULT_CODEX_MODEL,
        validation_alias="CODEX_MODEL_ID",
    )
    llm_gateway_base_url: str = "http://localhost:3000/v1"
    llm_api_key: str = ""
    llm_default_engine: Literal["codex_cli"] = "codex_cli"
    locked_model_id: str = ""
    deconstruct_model_id: str = ""
    deconstruct_api_key: str = ""
    agent_allowed_tools: str = "Read,Write,Edit,Glob,Grep"

    # Per-user BYOK Fernet encryption & Intranet ASR
    key_encryption_secret: str = ""
    require_byok: bool = True
    seed_demo_byok_user: str = "zhangsan"
    asr_base_url: str = ""
    asr_model: str = "paraformer-large-asr-zh"

    # Concurrency & Safety Controls
    ds_static_batch_enabled: bool = False
    run_timeout_seconds: int = Field(default=1800, le=MAX_RUN_TIMEOUT_SECONDS)
    interaction_summary_timeout_seconds: PositiveInt = 90
    deconstruct_timeout_seconds: int = 600
    log_level: str = "INFO"
    log_file: Optional[str] = None
    log_retention_days: int = 14
    max_concurrent_runs: int = 10
    max_agent_steps: int = 10

    # Phase 5: MasterGo MCP Adapter
    mastergo_node_bin: str = "/usr/bin/node"
    mastergo_mcp_entry: str = str(
        (BASE_DIR / "mastergo-adapter" / "node_modules" / "@mastergo" / "magic-mcp" / "dist" / "index.js").resolve()
    )
    mastergo_max_concurrent_imports: int = 2
    mastergo_bundle_ttl_hours: int = 24

    # Optional built frontend dist directory for single-package serving
    frontend_dist_dir: str = str((BASE_DIR.parent / "frontend" / "dist").resolve())

    @field_validator("protoforge_runner_engine", "llm_default_engine", mode="before")
    @classmethod
    def normalize_legacy_engine(cls, value: str) -> str:
        if value in ("cc_cli", "direct_anthropic", "static_batch", "cc_required"):
            return "codex_cli"
        return value

    @model_validator(mode="after")
    def resolve_model_defaults(self) -> Settings:
        self.codex_model_id = self.codex_model_id.strip() or DEFAULT_CODEX_MODEL
        # SFS and deconstruction still consume the legacy field.
        self.locked_model_id = self.locked_model_id.strip() or self.codex_model_id
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def work_path(self) -> Path:
        p = Path(self.storage_work_dir)
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def nas_path(self) -> Path:
        p = Path(self.storage_nas_dir)
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def parsed_mock_users(self) -> dict[str, tuple[str, str]]:
        result: dict[str, tuple[str, str]] = {}
        for item in self.mock_ldap_users.split(","):
            item = item.strip()
            if not item:
                continue
            parts = item.split(":", 2)
            if len(parts) >= 2:
                uname = parts[0].strip()
                pwd = parts[1].strip()
                display = parts[2].strip() if len(parts) > 2 else uname
                result[uname] = (pwd, display)
        return result


settings = Settings()
