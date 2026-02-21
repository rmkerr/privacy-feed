from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class SourceType(str, Enum):
    RSS = "rss"
    HTML = "html"


class ItemStatus(str, Enum):
    NEW = "new"
    TRIAGED = "triaged"
    SHORTLISTED = "shortlisted"
    STORY_IDEA = "story_idea"
    PUBLISHED = "published"
    HIDDEN = "hidden"
    ARCHIVED = "archived"


class ItemPriority(str, Enum):
    P0 = "p0"
    P1 = "p1"
    P2 = "p2"
    P3 = "p3"


class RunStatus(str, Enum):
    STARTED = "started"
    SUCCEEDED = "succeeded"
    PARTIAL = "partial"
    FAILED = "failed"


class SourceHealth(str, Enum):
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    MANUAL_REVIEW_REQUIRED = "manual_review_required"


class SourceIssueState(str, Enum):
    OPEN = "open"
    SNOOZED = "snoozed"
    RESOLVED = "resolved"


class SourceIssueSeverity(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


@dataclass(slots=True)
class SourceConfig:
    id: str
    name: str
    source_type: SourceType
    cadence: str
    enabled: bool
    urls: list[str]
    parser: str | None = None
    language_hint: str | None = None
    respect_robots: bool | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class CandidateItem:
    source_id: str
    title: str
    url: str
    published_at: str | None
    excerpt: str | None = None
    external_id: str | None = None
    lang_hint: str | None = None
    body_text: str | None = None


@dataclass(slots=True)
class IngestResult:
    new_items: int = 0
    duplicate_items: int = 0
    errors: int = 0
