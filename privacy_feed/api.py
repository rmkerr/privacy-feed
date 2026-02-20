from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from .config import Settings, load_settings
from .db import Database
from .digest import build_digest
from .ingest import IngestionService
from .models import ItemStatus


logger = logging.getLogger(__name__)


VALID_STATUSES = {status_value.value for status_value in ItemStatus}


class PatchItemPayload(BaseModel):
    status: str | None = None
    tags: list[str] | None = None


class ItemNotePayload(BaseModel):
    note: str


class ManualRunPayload(BaseModel):
    source_id: str | None = None



def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    db = Database(settings.database_path)
    db.init_db()
    ingestion = IngestionService(settings, db)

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
        return RedirectResponse(url=request.url_for("inbox_page"), status_code=status.HTTP_307_TEMPORARY_REDIRECT)

    @app.get("/api/items")
    def api_items(
        status_value: str | None = Query(None, alias="status"),
        source: str | None = None,
        tag: str | None = None,
        from_date: str | None = Query(None, alias="from"),
        to_date: str | None = Query(None, alias="to"),
        q: str | None = None,
        sort: str = "discovered_at",
    ):
        rows = db.query_items(
            status=status_value,
            source=source,
            tag=tag,
            from_date=from_date,
            to_date=to_date,
            q=q,
            sort_by=sort,
        )
        items = []
        for row in rows:
            payload = dict(row)
            payload["tags"] = db.get_item_tags(int(row["id"]))
            items.append(payload)
        return {"items": items, "count": len(items)}

    @app.patch("/api/items/{item_id}")
    def api_patch_item(item_id: int, payload: PatchItemPayload):
        if payload.status and payload.status not in VALID_STATUSES:
            raise HTTPException(status_code=400, detail="invalid status")

        item = db.get_item(item_id)
        if not item:
            raise HTTPException(status_code=404, detail="item not found")

        db.set_item_status_and_tags(item_id, status=payload.status, tags=payload.tags)
        updated = db.get_item(item_id)
        return {"item": dict(updated) if updated else None, "tags": db.get_item_tags(item_id)}

    @app.post("/api/items/{item_id}/notes")
    def api_post_item_note(item_id: int, payload: ItemNotePayload):
        note = (payload.note or "").strip()
        if not note:
            raise HTTPException(status_code=400, detail="note is required")

        item = db.get_item(item_id)
        if not item:
            raise HTTPException(status_code=404, detail="item not found")

        db.add_item_note(item_id, note)
        return {"notes": db.get_item_notes(item_id)}

    @app.get("/api/sources")
    def api_sources():
        return {"sources": db.list_sources()}

    @app.get("/api/sources/health")
    def api_sources_health():
        return {"sources": db.list_sources_health()}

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

    @app.get("/api/exports/digest")
    def api_export_digest(
        period: str = "daily",
        date: str = Query(default_factory=lambda: datetime.now(timezone.utc).date().isoformat()),
    ):
        try:
            markdown = build_digest(db, period=period, date_value=date)
            return {"period": period, "date": date, "markdown": markdown}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.get("/inbox", response_class=HTMLResponse, name="inbox_page")
    def inbox_page(
        request: Request,
        status_value: str = Query(ItemStatus.NEW.value, alias="status"),
        source: str | None = None,
        tag: str | None = None,
        q: str | None = None,
        language: str | None = None,
        sort: str = "discovered_at",
    ):
        rows = db.query_items(status=status_value or None, source=source, tag=tag, q=q, sort_by=sort)
        items = []
        for row in rows:
            payload = dict(row)
            payload["tags"] = db.get_item_tags(int(row["id"]))
            if language and payload.get("lang") != language:
                continue
            items.append(payload)

        return templates.TemplateResponse(
            "inbox.html",
            {
                "request": request,
                "items": items,
                "sources": db.list_sources(),
                "selected_status": status_value,
                "selected_source": source,
                "selected_tag": tag,
                "selected_q": q,
                "selected_language": language,
                "selected_sort": sort,
                "statuses": sorted(VALID_STATUSES),
            },
        )

    @app.api_route("/items/{item_id}", methods=["GET", "POST"], response_class=HTMLResponse, name="item_detail_page")
    async def item_detail_page(request: Request, item_id: int):
        item = db.get_item(item_id)
        if not item:
            raise HTTPException(status_code=404, detail="Not found")

        if request.method == "POST":
            form = await request.form()
            action = form.get("action")
            if action == "update":
                status_form = form.get("status")
                tags_csv = form.get("tags", "")
                tags = [t.strip() for t in tags_csv.split(",") if t.strip()]
                if status_form not in VALID_STATUSES:
                    status_form = None
                db.set_item_status_and_tags(item_id, status=status_form, tags=tags)
            elif action == "note":
                note = (form.get("note") or "").strip()
                if note:
                    db.add_item_note(item_id, note)
            return RedirectResponse(url=request.url_for("item_detail_page", item_id=item_id), status_code=status.HTTP_303_SEE_OTHER)

        return templates.TemplateResponse(
            "item_detail.html",
            {
                "request": request,
                "item": dict(item),
                "notes": db.get_item_notes(item_id),
                "tags": db.get_item_tags(item_id),
                "statuses": sorted(VALID_STATUSES),
            },
        )

    @app.get("/sources", response_class=HTMLResponse, name="sources_page")
    def sources_page(request: Request):
        return templates.TemplateResponse(
            "sources.html",
            {
                "request": request,
                "sources": db.list_sources_health(),
                "runs": db.latest_runs(20),
            },
        )

    @app.get("/exports", response_class=HTMLResponse, name="exports_page")
    def exports_page(
        request: Request,
        period: str = "daily",
        date: str = Query(default_factory=lambda: datetime.now(timezone.utc).date().isoformat()),
        generate: str | None = None,
    ):
        content = None
        if generate == "1":
            try:
                content = build_digest(db, period=period, date_value=date)
            except ValueError as exc:
                content = f"Error: {exc}"

        return templates.TemplateResponse(
            "exports.html",
            {
                "request": request,
                "period": period,
                "date_value": date,
                "content": content,
            },
        )

    return app
