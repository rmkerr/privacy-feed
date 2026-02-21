from __future__ import annotations

import argparse
import logging
from pathlib import Path

import uvicorn

from .api import create_app
from .config import load_settings
from .db import Database
from .digest import export_digest_file
from .ingest import IngestionService


logger = logging.getLogger("privacy_feed")


def configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="privacy-feed", description="Privacy Feed Monitor v1")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init-db", help="Initialize sqlite schema and source registry")
    sub.add_parser("migrate", help="Apply schema/data migrations to existing sqlite data")

    run_parser = sub.add_parser("run", help="Execute ingestion run")
    run_parser.add_argument("--all", action="store_true", help="Run all enabled sources")
    run_parser.add_argument("--source", dest="source_id", help="Run one source by id")
    run_parser.add_argument("--failed-only", action="store_true", help="Reprocess only sources requiring manual review")

    export_parser = sub.add_parser("export", help="Export data")
    export_sub = export_parser.add_subparsers(dest="export_command", required=True)
    digest_parser = export_sub.add_parser("digest", help="Export markdown digest")
    digest_parser.add_argument("--period", choices=["daily", "weekly"], required=True)
    digest_parser.add_argument("--date", required=True, help="Anchor date in YYYY-MM-DD")
    digest_parser.add_argument("--out", required=True, help="Output markdown file path")

    serve_parser = sub.add_parser("serve", help="Run web server")
    serve_parser.add_argument("--host", default="127.0.0.1")
    serve_parser.add_argument("--port", type=int, default=8080)

    return parser


def cmd_init_db() -> int:
    settings = load_settings()
    configure_logging(settings.log_level)
    db = Database(settings.database_path)
    db.init_db()
    ingestion = IngestionService(settings, db)
    sources = ingestion.bootstrap_sources()
    logger.info("initialized db=%s sources=%s", settings.database_path, len(sources))
    return 0


def cmd_migrate() -> int:
    settings = load_settings()
    configure_logging(settings.log_level)
    db = Database(settings.database_path)
    db.init_db()
    db.migrate_schema_and_data()
    logger.info("migrated db=%s", settings.database_path)
    return 0


def cmd_run(source_id: str | None, failed_only: bool) -> int:
    settings = load_settings()
    configure_logging(settings.log_level)
    db = Database(settings.database_path)
    db.init_db()
    ingestion = IngestionService(settings, db)

    if failed_only:
        summary = ingestion.run_failed_sources(trigger="cli_failed_only")
    else:
        summary = ingestion.run(trigger="cli", source_id=source_id)

    logger.info(
        "run_id=%s status=%s new_items=%s duplicate_items=%s errors=%s",
        summary.run_id,
        summary.status.value,
        summary.new_items,
        summary.duplicate_items,
        summary.errors,
    )
    return 0 if summary.errors == 0 else 1


def cmd_export_digest(period: str, date_value: str, out_path: str) -> int:
    settings = load_settings()
    configure_logging(settings.log_level)
    db = Database(settings.database_path)
    db.init_db()
    output = export_digest_file(db, period=period, date_value=date_value, out_path=Path(out_path))
    logger.info("digest exported path=%s", output)
    return 0


def cmd_serve(host: str, port: int) -> int:
    settings = load_settings()
    configure_logging(settings.log_level)
    app = create_app(settings)
    uvicorn.run(app, host=host, port=port)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "init-db":
        return cmd_init_db()

    if args.command == "migrate":
        return cmd_migrate()

    if args.command == "run":
        if not args.all and not args.source_id and not args.failed_only:
            parser.error("run requires one of --all, --source, or --failed-only")
        return cmd_run(source_id=args.source_id, failed_only=args.failed_only)

    if args.command == "export" and args.export_command == "digest":
        return cmd_export_digest(period=args.period, date_value=args.date, out_path=args.out)

    if args.command == "serve":
        return cmd_serve(host=args.host, port=args.port)

    parser.error("unsupported command")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
