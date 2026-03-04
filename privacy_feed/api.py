from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Query, Request, Response, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, ConfigDict
from sqlalchemy.exc import IntegrityError

from .briefs import build_brief, build_daily_brief
from .config import Settings, load_settings
from .db import Database
from .ingest import IngestionService
from .models import ItemStatus, SourceConfig, SourceIssueSeverity, SourceIssueState, SourceType
from .normalize import canonicalize_url, compute_dedupe_key, detect_language, normalize_title
from .translation import PageSummarizer, ReviewAssistant


logger = logging.getLogger(__name__)


VALID_STATUSES = {status_value.value for status_value in ItemStatus}
VALID_ISSUE_STATES = {state_value.value for state_value in SourceIssueState}
VALID_ISSUE_SEVERITIES = {severity_value.value for severity_value in SourceIssueSeverity}

THEME_TAXONOMY = [
    "enforcement",
    "policy",
    "litigation",
    "adtech",
    "ai",
    "children",
    "health",
    "biometrics",
    "cross_border",
    "security",
]

MANUAL_SOURCE_ID = "manual_links"
MANUAL_SOURCE_NAME = "Manual Links"


class PatchItemPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str | None = None
    tags: list[str] | None = None
    theme_tags: list[str] | None = None
    note_append: str | None = None


class ManualRunPayload(BaseModel):
    source_id: str | None = None


class ManualItemPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str
    title: str | None = None
    excerpt: str | None = None
    tags: list[str] | None = None
    theme_tags: list[str] | None = None
    note: str | None = None


class PatchSourceIssuePayload(BaseModel):
    state: str | None = None
    severity: str | None = None
    snoozed_until: str | None = None
    note: str | None = None


def _today_utc() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _query_flag(value: str | None) -> bool:
    if value is None:
        return False
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _default_manual_title(url: str) -> str:
    parsed = urlparse(url)
    path_segments = [segment for segment in parsed.path.split("/") if segment]
    if path_segments:
        candidate = path_segments[-1].replace("-", " ").replace("_", " ").strip()
        if candidate:
            return candidate.title()
    return url


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    db = Database(settings.database_path)
    db.init_db()
    ingestion = IngestionService(settings, db)
    assistant = ReviewAssistant(settings)
    page_summarizer = PageSummarizer(settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        ingestion.bootstrap_sources()
        try:
            yield
        finally:
            db.close()

    app = FastAPI(title="Privacy Feed Monitor", lifespan=lifespan)
    app.state.settings = settings
    app.state.db = db
    app.state.ingestion = ingestion

    templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
    app.state.templates = templates
    app.mount(
        "/static",
        StaticFiles(directory=str(Path(__file__).parent / "static")),
        name="static",
    )

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/")
    def root(request: Request):
        return RedirectResponse(url=request.url_for("review_page"), status_code=status.HTTP_307_TEMPORARY_REDIRECT)

    @app.get("/api/items")
    def api_items(
        status_value: str | None = Query(None, alias="status"),
        source: str | None = None,
        tag: str | None = None,
        theme_tag: str | None = None,
        priority: str | None = None,
        from_date: str | None = Query(None, alias="from"),
        to_date: str | None = Query(None, alias="to"),
        q: str | None = None,
        sort: str = "published_at",
    ):
        if status_value and status_value not in VALID_STATUSES:
            raise HTTPException(status_code=400, detail="invalid status")
        if priority is not None:
            raise HTTPException(status_code=400, detail="priority filter is no longer supported")

        rows = db.query_items(
            status=status_value,
            source=source,
            tag=tag,
            theme_tag=theme_tag,
            from_date=from_date,
            to_date=to_date,
            q=q,
            sort_by=sort,
            date_field="published_at",
        )
        items = []
        for row in rows:
            payload = dict(row)
            payload["tags"] = db.get_item_tags(int(row["id"]))
            payload["theme_tags"] = db.get_item_theme_tags(int(row["id"]))
            items.append(payload)
        return {"items": items, "count": len(items)}

    @app.patch("/api/items/{item_id}")
    def api_patch_item(item_id: int, payload: PatchItemPayload):
        if payload.status and payload.status not in VALID_STATUSES:
            raise HTTPException(status_code=400, detail="invalid status")
        invalid_theme_tags = sorted({t for t in (payload.theme_tags or []) if t not in THEME_TAXONOMY})
        if invalid_theme_tags:
            raise HTTPException(status_code=400, detail=f"invalid theme tags: {', '.join(invalid_theme_tags)}")

        item = db.get_item(item_id)
        if not item:
            raise HTTPException(status_code=404, detail="item not found")

        try:
            updated = db.set_item_review(
                item_id=item_id,
                status=payload.status,
                tags=payload.tags,
                theme_tags=payload.theme_tags,
                note_append=payload.note_append,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))

        if not updated:
            raise HTTPException(status_code=404, detail="item not found")

        updated["tags"] = db.get_item_tags(item_id)
        updated["theme_tags"] = db.get_item_theme_tags(item_id)
        updated["notes"] = db.get_item_notes(item_id)
        return {"item": updated}

    @app.post("/api/items/manual")
    def api_create_manual_item(payload: ManualItemPayload):
        raw_url = payload.url.strip()
        parsed_url = urlparse(raw_url)
        if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
            raise HTTPException(status_code=400, detail="url must be an absolute http(s) URL")

        invalid_theme_tags = sorted({t for t in (payload.theme_tags or []) if t not in THEME_TAXONOMY})
        if invalid_theme_tags:
            raise HTTPException(status_code=400, detail=f"invalid theme tags: {', '.join(invalid_theme_tags)}")

        canonical_url = canonicalize_url(raw_url)
        existing = db.find_item_by_canonical_url(canonical_url)
        if existing:
            existing_id = int(existing["id"])
            existing["tags"] = db.get_item_tags(existing_id)
            existing["theme_tags"] = db.get_item_theme_tags(existing_id)
            existing["notes"] = db.get_item_notes(existing_id)
            return {"created": False, "duplicate": True, "item": existing}

        title = (payload.title or "").strip() or _default_manual_title(canonical_url)
        excerpt = (payload.excerpt or "").strip() or None
        now_iso = datetime.now(timezone.utc).isoformat()
        normalized_title = normalize_title(title)
        dedupe_key = compute_dedupe_key(normalized_title, canonical_url, None)
        lang = detect_language(excerpt or title, hint="en")

        db.upsert_sources(
            [
                SourceConfig(
                    id=MANUAL_SOURCE_ID,
                    name=MANUAL_SOURCE_NAME,
                    source_type=SourceType.HTML,
                    cadence="manual",
                    enabled=True,
                    urls=[],
                    parser=None,
                    language_hint="en",
                    respect_robots=False,
                    metadata={"manual": True},
                )
            ]
        )

        item_payload = {
            "source_id": MANUAL_SOURCE_ID,
            "external_id": canonical_url,
            "canonical_url": canonical_url,
            "original_url": raw_url,
            "title": title,
            "normalized_title": normalized_title,
            "published_at": None,
            "published_date_bucket": None,
            "discovered_at": now_iso,
            "reviewed_at": None,
            "lang": lang,
            "excerpt": excerpt,
            "excerpt_en": None,
            "body_text": None,
            "dedupe_key": dedupe_key,
            "status": ItemStatus.NEW.value,
            "translation_provider": None,
            "llm_rank": None,
            "llm_rank_reason": None,
            "assist_summary": None,
            "assist_angle": None,
            "page_summary_en": None,
            "is_primary": 1,
            "primary_item_id": None,
            "created_at": now_iso,
            "updated_at": now_iso,
        }

        try:
            item_id = db.insert_item(item_payload)
        except IntegrityError:
            existing = db.find_item_by_canonical_url(canonical_url)
            if not existing:
                raise HTTPException(status_code=409, detail="duplicate item detected")
            existing_id = int(existing["id"])
            existing["tags"] = db.get_item_tags(existing_id)
            existing["theme_tags"] = db.get_item_theme_tags(existing_id)
            existing["notes"] = db.get_item_notes(existing_id)
            return {"created": False, "duplicate": True, "item": existing}

        updated = db.set_item_review(
            item_id=item_id,
            status=None,
            tags=payload.tags or [],
            theme_tags=payload.theme_tags or [],
            note_append=payload.note,
        )
        if not updated:
            raise HTTPException(status_code=500, detail="failed to create manual item")
        updated["tags"] = db.get_item_tags(item_id)
        updated["theme_tags"] = db.get_item_theme_tags(item_id)
        updated["notes"] = db.get_item_notes(item_id)
        return {"created": True, "duplicate": False, "item": updated}

    @app.post("/api/items/{item_id}/assist")
    def api_item_assist(item_id: int):
        item = db.get_item(item_id)
        if not item:
            raise HTTPException(status_code=404, detail="item not found")

        summary, angle = assistant.generate(
            title=item.get("title") or "",
            excerpt=item.get("excerpt_en") or item.get("excerpt"),
            body_text=item.get("body_text"),
        )
        generated = bool(summary or angle)
        updated = None
        if generated:
            updated = db.set_item_assist(item_id, summary=summary, angle=angle)

        return {
            "available": bool(settings.openai_api_key),
            "generated": generated,
            "summary": summary,
            "angle": angle,
            "item": updated,
        }

    @app.post("/api/items/{item_id}/page-summary")
    def api_item_page_summary(item_id: int):
        item = db.get_item(item_id)
        if not item:
            raise HTTPException(status_code=404, detail="item not found")

        summary = (item.get("page_summary_en") or "").strip() or None
        generated = False
        updated = None

        if not summary:
            summary = page_summarizer.generate_english_summary(
                title=item.get("title") or "",
                page_text=item.get("body_text") or item.get("excerpt"),
            )
            if summary:
                generated = True
                updated = db.set_item_page_summary(item_id=item_id, summary_en=summary)
                if updated:
                    summary = (updated.get("page_summary_en") or "").strip() or summary

        return {
            "available": bool(settings.openai_api_key),
            "generated": generated,
            "summary": summary,
            "item": updated,
        }

    @app.get("/api/sources")
    def api_sources():
        return {"sources": db.list_sources()}

    @app.get("/api/sources/health")
    def api_sources_health():
        return {"sources": db.list_sources_health()}

    @app.get("/api/ops/issues")
    def api_ops_issues(state_value: str | None = Query(None, alias="state")):
        if state_value and state_value not in VALID_ISSUE_STATES:
            raise HTTPException(status_code=400, detail="invalid state")
        return {"issues": db.list_source_issues(state=state_value)}

    @app.patch("/api/ops/issues/{issue_id}")
    def api_patch_ops_issue(issue_id: int, payload: PatchSourceIssuePayload):
        if payload.state and payload.state not in VALID_ISSUE_STATES:
            raise HTTPException(status_code=400, detail="invalid state")
        if payload.severity and payload.severity not in VALID_ISSUE_SEVERITIES:
            raise HTTPException(status_code=400, detail="invalid severity")

        updated = db.update_source_issue(
            issue_id=issue_id,
            state=payload.state,
            severity=payload.severity,
            snoozed_until=payload.snoozed_until,
            note=payload.note,
        )
        if not updated:
            raise HTTPException(status_code=404, detail="issue not found")
        return {"issue": updated, "notes": db.get_source_issue_notes(issue_id)}

    @app.post("/api/runs/manual")
    def api_manual_run(payload: ManualRunPayload):
        run_summary = ingestion.run(trigger="manual_api", source_id=payload.source_id)
        return {
            "run_id": run_summary.run_id,
            "status": run_summary.status.value,
            "new_items": run_summary.new_items,
            "duplicate_items": run_summary.duplicate_items,
            "errors": run_summary.errors,
        }

    @app.get("/api/briefs/daily")
    def api_daily_brief(date: str = Query(default_factory=_today_utc), include_ai: str | None = None):
        try:
            return build_daily_brief(
                db,
                date_value=date,
                include_ai_summaries=_query_flag(include_ai),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.get("/api/briefs")
    def api_brief(
        window: str = Query("this_week"),
        anchor_date: str = Query(default_factory=_today_utc),
        start_date: str | None = None,
        end_date: str | None = None,
        include_ai: str | None = None,
    ):
        try:
            return build_brief(
                db,
                window=window,
                anchor_date=anchor_date,
                start_date=start_date,
                end_date=end_date,
                include_ai_summaries=_query_flag(include_ai),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.get("/inbox")
    def inbox_redirect(request: Request):
        return RedirectResponse(url=request.url_for("review_page"), status_code=status.HTTP_307_TEMPORARY_REDIRECT)

    @app.get("/review", response_class=HTMLResponse, name="review_page")
    def review_page(
        request: Request,
        item_id: int | None = None,
        source: str | None = None,
        q: str | None = None,
        sort: str = "published_at",
    ):
        now_utc = datetime.now(timezone.utc)
        review_window_start = now_utc - timedelta(days=30)
        rows = db.query_items(
            status=ItemStatus.NEW.value,
            source=source,
            from_date=review_window_start.isoformat(),
            to_date=now_utc.isoformat(),
            q=q,
            sort_by=sort,
            date_field="published_at",
            limit=500,
        )
        queue_items = []
        for row in rows:
            payload = dict(row)
            payload["tags"] = db.get_item_tags(int(row["id"]))
            payload["theme_tags"] = db.get_item_theme_tags(int(row["id"]))
            queue_items.append(payload)

        selected_item = None
        if queue_items:
            if item_id is not None:
                selected_item = next((entry for entry in queue_items if int(entry["id"]) == item_id), None)
            if not selected_item:
                selected_item = queue_items[0]

        selected_notes = db.get_item_notes(int(selected_item["id"])) if selected_item else []
        return templates.TemplateResponse(
            request,
            "review.html",
            {
                "request": request,
                "queue_items": queue_items,
                "selected_item": selected_item,
                "selected_notes": selected_notes,
                "sources": db.list_sources(),
                "selected_source": source,
                "selected_q": q,
                "selected_sort": sort,
                "review_window_days": 30,
                "reviewed_today": db.count_items_reviewed_on(_today_utc()),
                "queue_total": len(queue_items),
                "statuses": [
                    ItemStatus.NEW.value,
                    ItemStatus.FEATURED.value,
                    ItemStatus.LINKABLE.value,
                    ItemStatus.HIDDEN.value,
                ],
                "theme_taxonomy": THEME_TAXONOMY,
            },
        )

    @app.get("/briefs", response_class=HTMLResponse, name="briefs_page")
    def briefs_page(
        request: Request,
        window: str = Query("this_week"),
        anchor_date: str = Query(default_factory=_today_utc),
        start_date: str | None = None,
        end_date: str | None = None,
        include_ai: str | None = None,
        download: str | None = None,
    ):
        include_ai_value = _query_flag(include_ai)
        try:
            brief = build_brief(
                db,
                window=window,
                anchor_date=anchor_date,
                start_date=start_date,
                end_date=end_date,
                include_ai_summaries=include_ai_value,
            )
            error_message = None
        except ValueError as exc:
            error_message = str(exc)
            brief = {
                "window": window,
                "anchor_date": anchor_date,
                "start_date": start_date or "",
                "end_date": end_date or "",
                "heading": "Privacy Brief",
                "range_label": "Invalid date range",
                "sections": [],
                "markdown": f"Error: {exc}\n",
            }

        if download == "1":
            start_label = str(brief.get("start_date") or "start")
            end_label = str(brief.get("end_date") or "end")
            filename = f"brief-{start_label}-to-{end_label}.md"
            return Response(
                content=str(brief["markdown"]),
                media_type="text/markdown",
                headers={"Content-Disposition": f"attachment; filename={filename}"},
            )

        return templates.TemplateResponse(
            request,
            "briefs.html",
            {
                "request": request,
                "window_value": brief["window"],
                "anchor_date_value": brief["anchor_date"],
                "start_date_value": brief["start_date"],
                "end_date_value": brief["end_date"],
                "heading": brief["heading"],
                "range_label": brief["range_label"],
                "error_message": error_message,
                "window_options": [
                    {"value": "this_week", "label": "This Week (Mon-Sun)"},
                    {"value": "day", "label": "Single Day"},
                    {"value": "custom", "label": "Custom Range"},
                ],
                "include_ai_value": include_ai_value,
                "sections": brief["sections"],
                "markdown": brief["markdown"],
            },
        )

    @app.get("/ops", response_class=HTMLResponse, name="ops_page")
    def ops_page(
        request: Request,
        state: str = Query(SourceIssueState.OPEN.value),
    ):
        selected_state = state if state in VALID_ISSUE_STATES else SourceIssueState.OPEN.value
        issues = db.list_source_issues(state=selected_state)
        for issue in issues:
            issue["notes"] = db.get_source_issue_notes(int(issue["id"]))[:3]

        return templates.TemplateResponse(
            request,
            "ops.html",
            {
                "request": request,
                "issues": issues,
                "selected_state": selected_state,
                "states": [SourceIssueState.OPEN.value, SourceIssueState.SNOOZED.value, SourceIssueState.RESOLVED.value],
                "severities": [
                    SourceIssueSeverity.LOW.value,
                    SourceIssueSeverity.MEDIUM.value,
                    SourceIssueSeverity.HIGH.value,
                    SourceIssueSeverity.CRITICAL.value,
                ],
                "sources": db.list_sources_health(),
                "runs": db.latest_runs(20),
            },
        )

    @app.get("/sources", response_class=HTMLResponse, name="sources_page")
    def sources_page(request: Request):
        return templates.TemplateResponse(
            request,
            "sources.html",
            {
                "request": request,
                "sources": db.list_sources_health(),
                "runs": db.latest_runs(20),
            },
        )

    @app.get("/exports")
    def exports_redirect(request: Request):
        return RedirectResponse(url=request.url_for("briefs_page"), status_code=status.HTTP_307_TEMPORARY_REDIRECT)

    return app
