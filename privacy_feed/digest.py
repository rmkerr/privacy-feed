from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from .db import Database


def resolve_period_window(period: str, date_value: str) -> tuple[str, str, datetime]:
    anchor = datetime.fromisoformat(date_value).replace(tzinfo=timezone.utc)
    if period == "daily":
        start = anchor.replace(hour=0, minute=0, second=0, microsecond=0)
        end = anchor.replace(hour=23, minute=59, second=59, microsecond=999999)
    elif period == "weekly":
        end = anchor.replace(hour=23, minute=59, second=59, microsecond=999999)
        start = (end - timedelta(days=6)).replace(hour=0, minute=0, second=0, microsecond=0)
    else:
        raise ValueError("period must be daily or weekly")
    return start.isoformat(), end.isoformat(), anchor



def render_digest_markdown(rows, period: str, anchor: datetime) -> str:
    lines: list[str] = []
    lines.append(f"# Privacy Feed Digest ({period})")
    lines.append("")
    lines.append(f"Date: {anchor.date().isoformat()}")
    lines.append("")

    grouped: dict[str, list] = {}
    for row in rows:
        status = row["status"]
        grouped.setdefault(status, []).append(row)

    order = ["new", "triaged", "shortlisted", "story_idea", "published"]
    for status in order:
        entries = grouped.get(status, [])
        if not entries:
            continue
        lines.append(f"## {status}")
        for item in entries:
            published = (item.get("published_at") or item["discovered_at"] or "")[:10]
            source_name = item["source_name"]
            title = item["title"].replace("\n", " ").strip()
            url = item["canonical_url"]
            lines.append(f"- [{title}]({url}) - {source_name} ({published})")
            if item["excerpt_en"]:
                lines.append(f"  - EN excerpt: {item['excerpt_en'][:220]}")
            elif item["excerpt"]:
                lines.append(f"  - Excerpt: {item['excerpt'][:220]}")
        lines.append("")

    if len(lines) <= 4:
        lines.append("No items for this period.")

    return "\n".join(lines).strip() + "\n"



def build_digest(db: Database, period: str, date_value: str) -> str:
    start_iso, end_iso, anchor = resolve_period_window(period, date_value)
    rows = db.list_items_for_digest(start_iso, end_iso)
    return render_digest_markdown(rows, period, anchor)



def export_digest_file(db: Database, period: str, date_value: str, out_path: Path) -> Path:
    content = build_digest(db, period, date_value)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(content, encoding="utf-8")
    return out_path
