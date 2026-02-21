from __future__ import annotations

from datetime import datetime, timezone

from .db import Database
from .models import ItemPriority, ItemStatus


def resolve_daily_window(date_value: str) -> tuple[str, str, datetime]:
    anchor = datetime.fromisoformat(date_value).replace(tzinfo=timezone.utc)
    start = anchor.replace(hour=0, minute=0, second=0, microsecond=0)
    end = anchor.replace(hour=23, minute=59, second=59, microsecond=999999)
    return start.isoformat(), end.isoformat(), anchor


def _section_template(key: str, title: str) -> dict:
    return {"key": key, "title": title, "items": []}


def build_daily_brief(db: Database, date_value: str) -> dict[str, object]:
    start_iso, end_iso, anchor = resolve_daily_window(date_value)
    rows = db.list_items_for_brief(start_iso, end_iso)

    sections = {
        "p0": _section_template("p0", "Urgent (P0)"),
        "p1": _section_template("p1", "High Priority (P1)"),
        "p2": _section_template("p2", "Medium Priority (P2)"),
        "story_idea": _section_template("story_idea", "Story Ideas"),
    }

    for row in rows:
        if row["status"] == ItemStatus.STORY_IDEA.value:
            sections["story_idea"]["items"].append(row)
            continue

        priority = row.get("priority")
        if priority == ItemPriority.P0.value:
            sections["p0"]["items"].append(row)
        elif priority == ItemPriority.P1.value:
            sections["p1"]["items"].append(row)
        elif priority == ItemPriority.P2.value:
            sections["p2"]["items"].append(row)

    ordered_sections = [sections["p0"], sections["p1"], sections["p2"], sections["story_idea"]]

    markdown_lines: list[str] = []
    markdown_lines.append("# Daily Privacy Brief")
    markdown_lines.append("")
    markdown_lines.append(f"Date: {anchor.date().isoformat()}")
    markdown_lines.append("")

    for section in ordered_sections:
        items = section["items"]
        if not items:
            continue

        markdown_lines.append(f"## {section['title']}")
        for item in items:
            title = (item["title"] or "").replace("\n", " ").strip()
            source_name = item.get("source_name") or item.get("source_id")
            published = (item.get("published_at") or item.get("discovered_at") or "")[:10]
            url = item.get("canonical_url") or item.get("original_url") or ""
            markdown_lines.append(f"- [{title}]({url}) - {source_name} ({published})")
            if item.get("assist_angle"):
                markdown_lines.append(f"  - Angle: {item['assist_angle'][:200]}")
            elif item.get("assist_summary"):
                markdown_lines.append(f"  - Summary: {item['assist_summary'][:220]}")
            elif item.get("excerpt_en"):
                markdown_lines.append(f"  - Excerpt: {item['excerpt_en'][:220]}")
            elif item.get("excerpt"):
                markdown_lines.append(f"  - Excerpt: {item['excerpt'][:220]}")
        markdown_lines.append("")

    if len(markdown_lines) <= 4:
        markdown_lines.append("No qualifying items for this date.")

    markdown = "\n".join(markdown_lines).strip() + "\n"

    return {
        "date": anchor.date().isoformat(),
        "sections": ordered_sections,
        "markdown": markdown,
    }
