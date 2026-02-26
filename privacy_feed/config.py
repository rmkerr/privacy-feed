from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


DEFAULT_USER_AGENT = "privacy-feed-monitor/0.1 (+https://local.privacy-feed)"


def _load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        key = key.strip()
        value = value.strip().strip("\"").strip("'")
        os.environ[key] = value


@dataclass(slots=True)
class Settings:
    database_path: Path
    sources_path: Path
    log_level: str
    user_agent: str
    rate_limit_per_domain_seconds: float
    respect_robots_default: bool
    translation_enabled: bool
    translation_model: str
    assist_model: str
    page_summary_model: str
    openai_api_key: str | None
    llm_ranking_enabled: bool
    max_retries: int
    backoff_base_seconds: float



def strtobool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    lowered = value.strip().lower()
    if lowered in {"1", "true", "yes", "on"}:
        return True
    if lowered in {"0", "false", "no", "off"}:
        return False
    return default



def load_settings(base_dir: Path | None = None) -> Settings:
    root = base_dir or Path.cwd()
    _load_env_file(root / ".env")
    database_path = Path(os.getenv("PRIVACY_FEED_DB_PATH", root / "data" / "privacy_feed.db"))
    sources_path = Path(os.getenv("PRIVACY_FEED_SOURCES_PATH", root / "sources.yaml"))
    database_path.parent.mkdir(parents=True, exist_ok=True)
    return Settings(
        database_path=database_path,
        sources_path=sources_path,
        log_level=os.getenv("PRIVACY_FEED_LOG_LEVEL", "INFO"),
        user_agent=os.getenv("PRIVACY_FEED_USER_AGENT", DEFAULT_USER_AGENT),
        rate_limit_per_domain_seconds=float(os.getenv("PRIVACY_FEED_RATE_LIMIT_SECONDS", "1.0")),
        respect_robots_default=strtobool(os.getenv("PRIVACY_FEED_RESPECT_ROBOTS"), True),
        translation_enabled=strtobool(os.getenv("PRIVACY_FEED_TRANSLATION_ENABLED"), True),
        translation_model=os.getenv("PRIVACY_FEED_TRANSLATION_MODEL", "gpt-4o-mini"),
        assist_model=os.getenv("PRIVACY_FEED_ASSIST_MODEL", "gpt-4o-mini"),
        page_summary_model=os.getenv("PRIVACY_FEED_PAGE_SUMMARY_MODEL", "gpt-5.2"),
        openai_api_key=os.getenv("OPENAI_API_KEY"),
        llm_ranking_enabled=strtobool(os.getenv("PRIVACY_FEED_LLM_RANKING_ENABLED"), False),
        max_retries=int(os.getenv("PRIVACY_FEED_MAX_RETRIES", "3")),
        backoff_base_seconds=float(os.getenv("PRIVACY_FEED_BACKOFF_BASE_SECONDS", "1.5")),
    )
