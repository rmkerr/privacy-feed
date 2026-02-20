from __future__ import annotations

from dataclasses import dataclass

from .config import Settings


@dataclass(slots=True)
class RankingResult:
    rank: float | None = None
    reason: str | None = None


class RankingService:
    def __init__(self, settings: Settings):
        self.settings = settings

    def rank_item(self, title: str, excerpt: str | None) -> RankingResult:
        # Scaffold only: feature remains disabled by default in v1.
        if not self.settings.llm_ranking_enabled:
            return RankingResult(rank=None, reason=None)

        # Placeholder deterministic score for future integration plumbing.
        score = min(1.0, max(0.0, len((title or "") + (excerpt or "")) / 2000.0))
        return RankingResult(rank=score, reason="placeholder_length_score")
