# Privacy Feed Monitor v1

Local single-user scraper + review UI for privacy/news monitoring.

## Features
- FastAPI web/API layer with Jinja-rendered review pages
- SQLAlchemy-backed SQLite persistence
- Ingestion pipeline: `SourceRegistry -> Fetcher (rss/html) -> Normalizer -> Dedupe -> Persist`
- Source coverage from `sources.yaml` (10 feed-first + CPPA + Ireland DPC custom HTML adapters)
- Dedupe by canonical URL and normalized-title date bucket
- Source health tracking (`healthy`, `degraded`, `manual_review_required`)
- Inbox UI with triage states (`new`, `saved`, `hidden`, `in_review`, `archived`, `story_idea`, `published`)
- Notes/tags, source health dashboard, markdown digest export
- Excerpt translation hook via OpenAI API
- LLM ranking schema/hooks scaffolded but disabled by default

## Setup
1. Create venv and install dependencies (if network access available):
   ```bash
   pip install -e .
   ```
2. Copy env file:
   ```bash
   cp .env.example .env
   ```
3. Initialize DB and source registry:
   ```bash
   ./privacy-feed init-db
   ```

## CLI
- Initialize database:
  ```bash
  ./privacy-feed init-db
  ```
- Run all sources:
  ```bash
  ./privacy-feed run --all
  ```
- Run one source:
  ```bash
  ./privacy-feed run --source ftc
  ```
- Reprocess sources requiring manual review:
  ```bash
  ./privacy-feed run --failed-only
  ```
- Export digest:
  ```bash
  ./privacy-feed export digest --period daily --date 2026-02-19 --out ./exports/daily-2026-02-19.md
  ```
- Serve web UI:
  ```bash
  ./privacy-feed serve --host 127.0.0.1 --port 8080
  ```

## Web UI
- Inbox: `/inbox`
- Item detail: `/items/<id>`
- Source health: `/sources`
- Digest preview: `/exports`

## API
- `GET /healthz`
- `GET /api/items?status=&source=&tag=&from=&to=&q=`
- `PATCH /api/items/{id}`
- `POST /api/items/{id}/notes`
- `GET /api/sources`
- `GET /api/sources/health`
- `POST /api/runs/manual`
- `GET /api/exports/digest?period=daily|weekly&date=YYYY-MM-DD`

## Scheduling
Install cron entries (daily ingest + weekly digest):
```bash
./scripts/install_cron.sh
```

## Notes
- `sources.yaml` is JSON-compatible YAML for dependency-light parsing in this environment.
- Translation is best-effort and gracefully skipped when `OPENAI_API_KEY` is missing.
- HTTP-first scraper mode; blocked sources are marked `manual_review_required`.
