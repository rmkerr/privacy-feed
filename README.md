# Privacy Feed Monitor v1

Local single-user scraper + review UI for privacy/news monitoring.

## Features
- FastAPI web/API layer with Jinja-rendered review pages
- SQLAlchemy-backed SQLite persistence
- Ingestion pipeline: `SourceRegistry -> Fetcher (rss/html) -> Normalizer -> Dedupe -> Persist`
- Source coverage from `sources.yaml` (11 feed-first + CPPA + Ireland DPC + PIPC Korea + FPF blog custom HTML adapters)
- Dedupe by canonical URL and normalized-title date bucket
- Source health tracking (`healthy`, `degraded`, `manual_review_required`)
- Review queue UI with editorial states (`new`, `featured`, `linkable`, `hidden`)
- Manual link capture from the review page (drop in URLs you find and queue them for triage)
- Theme/custom tags, notes, optional AI assist (summary + angle)
- Flexible brief generation (weekly default + custom ranges + markdown export)
- Ops queue for source issues (`open`, `snoozed`, `resolved`) with severity + notes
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
- Apply migrations for existing DBs:
  ```bash
  ./privacy-feed migrate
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
- Review queue: `/review` (and `/inbox` redirects here)
- Briefs: `/briefs` (defaults to `this_week` with Monday start)
- Ops queue: `/ops`
- Source health: `/sources`
- `/exports` redirects to `/briefs`

## API
- `GET /healthz`
- `GET /api/items?status=&source=&tag=&theme_tag=&from=&to=&q=`
- `PATCH /api/items/{id}`
- `POST /api/items/manual`
- `POST /api/items/{id}/assist`
- `GET /api/sources`
- `GET /api/sources/health`
- `GET /api/ops/issues?state=`
- `PATCH /api/ops/issues/{id}`
- `POST /api/runs/manual`
- `GET /api/briefs?window=this_week|day|custom&anchor_date=YYYY-MM-DD&start_date=YYYY-MM-DD&end_date=YYYY-MM-DD`
- `GET /api/briefs/daily?date=YYYY-MM-DD`

## Scheduling
Install cron entries (daily ingest + weekly digest):
```bash
./scripts/install_cron.sh
```

## Notes
- `sources.yaml` is JSON-compatible YAML for dependency-light parsing in this environment.
- Per-source transport/ingest overrides can be set via `metadata`, e.g. `"metadata": {"tls_verify": false, "fetch_article_body": true, "fetch_article_body_max_age_days": 14}` (or set `tls_verify` to a CA bundle path string).
- Translation is best-effort and gracefully skipped when `OPENAI_API_KEY` is missing.
- HTTP-first scraper mode; blocked sources are marked `manual_review_required`.
