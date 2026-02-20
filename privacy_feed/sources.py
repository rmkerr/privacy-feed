from __future__ import annotations

import json
from pathlib import Path

from .models import SourceConfig, SourceType


def load_source_configs(path: Path) -> list[SourceConfig]:
    if not path.exists():
        raise FileNotFoundError(f"Source config not found: {path}")

    raw = path.read_text(encoding="utf-8")
    payload = json.loads(raw)
    if not isinstance(payload, dict) or "sources" not in payload:
        raise ValueError("sources.yaml must be JSON-compatible with top-level 'sources' key")

    sources: list[SourceConfig] = []
    for source in payload["sources"]:
        source_type = SourceType(source["source_type"])
        sources.append(
            SourceConfig(
                id=source["id"],
                name=source["name"],
                source_type=source_type,
                cadence=source.get("cadence", "daily"),
                enabled=bool(source.get("enabled", True)),
                urls=list(source.get("urls", [])),
                parser=source.get("parser"),
                language_hint=source.get("language_hint"),
                respect_robots=source.get("respect_robots"),
                metadata=dict(source.get("metadata", {})),
            )
        )
    return sources


def filter_sources(
    sources: list[SourceConfig],
    source_id: str | None = None,
    include_disabled: bool = False,
) -> list[SourceConfig]:
    filtered = sources
    if source_id:
        filtered = [s for s in filtered if s.id == source_id]
    if not include_disabled:
        filtered = [s for s in filtered if s.enabled]
    return filtered
