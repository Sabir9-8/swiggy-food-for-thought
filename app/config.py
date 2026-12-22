"""Runtime configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass


PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(slots=True)
class Settings:
    use_mock_mcp: bool = True
    swiggy_im_mcp_url: str = "https://mcp.swiggy.com/im"
    swiggy_food_mcp_url: str = "https://mcp.swiggy.com/food"
    swiggy_oauth_auth_url: str = "https://mcp.swiggy.com/auth/authorize"
    swiggy_oauth_token_url: str = "https://mcp.swiggy.com/auth/token"
    swiggy_oauth_client_id: str = "swiggy-food-for-thought"
    swiggy_oauth_redirect_uri: str = "http://127.0.0.1:8000/auth/callback"
    swiggy_oauth_scope: str = "mcp:tools"
    nutrition_db_path: Path = field(default_factory=lambda: PROJECT_ROOT / "data" / "nutrition.db")
    token_store_path: Path = field(default_factory=lambda: PROJECT_ROOT / ".tokens" / "swiggy_oauth.json")
    telemetry_jsonl_path: Path | None = None
    llm_api_key: str = ""
    llm_api_url: str = ""
    llm_model: str = ""
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_curator_min_uncached: int = 4
    cors_origins: list[str] = field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"]
    )
    max_live_queries: int = 6
    supabase_url: str = ""
    supabase_service_role_key: str = ""
    profile_hash_secret: str = ""
    ui_redirect_url: str = ""
    cookie_secure: str = ""
    cookie_samesite: str = ""

    @classmethod
    def from_env(cls) -> "Settings":
        db_raw = os.getenv("NUTRITION_DB_PATH")
        token_raw = os.getenv("TOKEN_STORE_PATH")
        telemetry_raw = os.getenv("TELEMETRY_JSONL_PATH", "").strip()
        cors_raw = os.getenv("CORS_ORIGINS")
        cors_list = (
            [o.strip() for o in cors_raw.split(",") if o.strip()]
            if cors_raw
            else ["http://localhost:5173", "http://127.0.0.1:5173"]
        )
        llm_key = os.getenv("LLM_API_KEY", "").strip()
        llm_url = os.getenv("LLM_API_URL", "").strip()
        min_uncached_raw = os.getenv("GEMINI_CURATOR_MIN_UNCACHED", "").strip()
        try:
            min_uncached = max(1, int(min_uncached_raw)) if min_uncached_raw else 4
        except ValueError:
            min_uncached = 4
        gemini_key = (
            os.getenv("GEMINI_API_KEY", "")
            or os.getenv("GOOGLE_API_KEY", "")
            or (llm_key if not llm_url else "")
        ).strip()
        return cls(
            use_mock_mcp=_parse_bool(os.getenv("USE_MOCK_MCP"), True),
            swiggy_im_mcp_url=os.getenv("SWIGGY_IM_MCP_URL", "https://mcp.swiggy.com/im"),
            swiggy_food_mcp_url=os.getenv("SWIGGY_FOOD_MCP_URL", "https://mcp.swiggy.com/food"),
            swiggy_oauth_auth_url=os.getenv(
                "SWIGGY_OAUTH_AUTH_URL", "https://mcp.swiggy.com/auth/authorize"
            ),
            swiggy_oauth_token_url=os.getenv(
                "SWIGGY_OAUTH_TOKEN_URL", "https://mcp.swiggy.com/auth/token"
            ),
            swiggy_oauth_client_id=os.getenv("SWIGGY_OAUTH_CLIENT_ID", "swiggy-food-for-thought"),
            swiggy_oauth_redirect_uri=os.getenv(
                "SWIGGY_OAUTH_REDIRECT_URI", "http://127.0.0.1:8000/auth/callback"
            ),
            swiggy_oauth_scope=os.getenv("SWIGGY_OAUTH_SCOPE", "mcp:tools"),
            nutrition_db_path=Path(db_raw) if db_raw else PROJECT_ROOT / "data" / "nutrition.db",
            token_store_path=Path(token_raw) if token_raw else PROJECT_ROOT / ".tokens" / "swiggy_oauth.json",
            telemetry_jsonl_path=Path(telemetry_raw) if telemetry_raw else None,
            llm_api_key=llm_key,
            llm_api_url=llm_url,
            llm_model=os.getenv("LLM_MODEL", "").strip(),
            gemini_api_key=gemini_key,
            gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite",
            gemini_curator_min_uncached=min_uncached,
            cors_origins=cors_list,
            supabase_url=os.getenv("SUPABASE_URL", "").strip().rstrip("/"),
            supabase_service_role_key=os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip(),
            profile_hash_secret=os.getenv("PROFILE_HASH_SECRET", "").strip(),
            ui_redirect_url=os.getenv("UI_REDIRECT_URL", "").strip().rstrip("/"),
            cookie_secure=os.getenv("COOKIE_SECURE", "").strip().lower(),
            cookie_samesite=os.getenv("COOKIE_SAMESITE", "").strip().lower(),
        )


def get_settings() -> Settings:
    return Settings.from_env()
