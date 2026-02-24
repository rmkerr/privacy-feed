from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import TYPE_CHECKING

from .models import ItemPriority, ItemStatus

if TYPE_CHECKING:
    from .db import Database


VALID_BRIEF_WINDOWS = {"day", "this_week", "custom"}


def _parse_iso_date(value: str, field_name: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"invalid {field_name}: expected YYYY-MM-DD") from exc


def _range_bounds(start_day: date, end_day: date) -> tuple[str, str]:
    start = datetime.combine(start_day, time.min, tzinfo=timezone.utc)
    end = datetime.combine(end_day, time.max, tzinfo=timezone.utc)
    return start.isoformat(), end.isoformat()


def resolve_daily_window(date_value: str) -> tuple[str, str, datetime]:
    anchor_day = _parse_iso_date(date_value, "date")
    start_iso, end_iso = _range_bounds(anchor_day, anchor_day)
    anchor = datetime.combine(anchor_day, time.min, tzinfo=timezone.utc)
    return start_iso, end_iso, anchor


def resolve_brief_window(
    window: str,
    anchor_date: str,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, str]:
    window_value = (window or "this_week").strip().lower()
    if window_value not in VALID_BRIEF_WINDOWS:
        raise ValueError("window must be one of: this_week, day, custom")

    anchor_day = _parse_iso_date(anchor_date, "anchor_date")

    if window_value == "custom":
        if not start_date or not end_date:
            raise ValueError("start_date and end_date are required for custom range")
        start_day = _parse_iso_date(start_date, "start_date")
        end_day = _parse_iso_date(end_date, "end_date")
        if start_day > end_day:
            raise ValueError("start_date must be on or before end_date")
    elif window_value == "day":
        start_day = anchor_day
        end_day = anchor_day
    else:
        # Monday-start calendar week.
        start_day = anchor_day - timedelta(days=anchor_day.weekday())
        end_day = start_day + timedelta(days=6)

    start_iso, end_iso = _range_bounds(start_day, end_day)

    if window_value == "day":
        heading = "Daily Privacy Brief"
        range_label = f"Date: {start_day.isoformat()}"
    elif window_value == "this_week":
        heading = "Weekly Privacy Brief"
        range_label = f"Week: {start_day.isoformat()} to {end_day.isoformat()} (Mon-Sun)"
    else:
        heading = "Privacy Brief"
        range_label = f"Range: {start_day.isoformat()} to {end_day.isoformat()}"

    return {
        "window": window_value,
        "anchor_date": anchor_day.isoformat(),
        "start_date": start_day.isoformat(),
        "end_date": end_day.isoformat(),
        "start_iso": start_iso,
        "end_iso": end_iso,
        "heading": heading,
        "range_label": range_label,
    }


def _section_template(key: str, title: str) -> dict:
    return {"key": key, "title": title, "items": []}


def build_brief(
    db: Database,
    *,
    window: str = "this_week",
    anchor_date: str,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, object]:
    context = resolve_brief_window(
        window=window,
        anchor_date=anchor_date,
        start_date=start_date,
        end_date=end_date,
    )
    start_iso = context["start_iso"]
    end_iso = context["end_iso"]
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
    markdown_lines.append(f"# {context['heading']}")
    markdown_lines.append("")
    markdown_lines.append(context["range_label"])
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
        markdown_lines.append("No qualifying items for this range.")

    markdown = "\n".join(markdown_lines).strip() + "\n"

    return {
        "window": context["window"],
        "anchor_date": context["anchor_date"],
        "start_date": context["start_date"],
        "end_date": context["end_date"],
        "heading": context["heading"],
        "range_label": context["range_label"],
        "sections": ordered_sections,
        "markdown": markdown,
    }


def build_daily_brief(db: Database, date_value: str) -> dict[str, object]:
    brief = build_brief(db, window="day", anchor_date=date_value)
    brief["date"] = brief["start_date"]
    return brief
