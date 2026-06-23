"""Collect parser samples and import them into the BTC news pipeline DB."""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from news_pipeline_storage import DEFAULT_CONFIG_PATH, DEFAULT_DB_PATH, connect, ingest_raw_news, load_config
from project_paths import runtime_file
from test_source_parsers_today import INPUT_XLSX, fetch_source, iso_z, read_sheet


def insert_source_health(
    conn: sqlite3.Connection,
    source_id: int,
    status: str,
    items_seen: int,
    items_ingested: int,
    error: str = "",
) -> None:
    conn.execute(
        """
        INSERT INTO source_health (
            source_id, checked_at_utc, status, items_seen, items_ingested, error
        )
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (source_id, iso_z(datetime.now(timezone.utc)), status, items_seen, items_ingested, error),
    )


def source_id_by_name(conn: sqlite3.Connection, source_name: str) -> int | None:
    row = conn.execute("SELECT id FROM sources WHERE name = ?", (source_name,)).fetchone()
    return int(row["id"]) if row else None


def collect_sources(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    sources = read_sheet(args.input, "source_registry")
    if args.source_regex:
        pattern = re.compile(args.source_regex, re.I)
        sources = [source for source in sources if pattern.search(" ".join(str(value) for value in source.values()))]
    if args.limit_sources:
        sources = sources[: args.limit_sources]

    end_utc = datetime.now(timezone.utc)
    start_utc = end_utc - timedelta(days=args.days)
    summary: list[dict[str, Any]] = []

    with connect(args.db) as conn:
        for index, source in enumerate(sources, start=1):
            result = fetch_source(source, start_utc, end_utc, args.timeout)
            ingested = 0
            source_name = source.get("source") or source.get("domain") or "unknown_source"
            source_type = source.get("source_type", "unknown")
            parser_type = source.get("parser_mode") or source.get("monitor_method") or "registry_parser"
            for item in result.events:
                payload = ingest_raw_news(
                    conn,
                    config,
                    source_name=source_name,
                    title=item.title or item.url,
                    text=item.title or item.url,
                    url=item.url,
                    published_at_utc=item.published_utc or None,
                    raw_payload=json.dumps(
                        {
                            "title": item.title,
                            "url": item.url,
                            "published_utc": item.published_utc,
                            "matched_keywords": item.matched_keywords,
                            "is_relevant": item.is_relevant,
                            "parser_status": result.parser_status,
                            "parser_url_used": result.parser_url_used,
                        },
                        ensure_ascii=False,
                    ),
                    source_type=source_type,
                    parser_type=parser_type,
                )
                if payload.get("status") == "candidate_stage1":
                    ingested += 1
            sid = source_id_by_name(conn, source_name)
            if sid is not None:
                insert_source_health(
                    conn,
                    sid,
                    result.parser_status,
                    result.items_seen_count,
                    ingested,
                    "" if result.parser_status.startswith("ok") else result.parser_reason,
                )
                conn.commit()
            row = {
                "index": index,
                "source": source_name,
                "status": result.parser_status,
                "reason": result.parser_reason,
                "items_seen": result.items_seen_count,
                "events_selected": len(result.events),
                "ingested_candidates": ingested,
                "parser_url_used": result.parser_url_used,
            }
            summary.append(row)
            print(json.dumps(row, ensure_ascii=False), flush=True)

    print(json.dumps({"sources_tested": len(sources), "window_start": iso_z(start_utc), "window_end": iso_z(end_utc), "summary": summary}, ensure_ascii=False, indent=2))


def import_truthsocial_xlsx(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    rows = read_sheet(args.xlsx, "posts")
    imported = 0
    with connect(args.db) as conn:
        for row in rows:
            text = (row.get("text") or "").strip()
            url = (row.get("post_url") or "").strip()
            account = (row.get("account") or "realDonaldTrump").strip()
            if not text and not url:
                continue
            title = text[:180] if text else f"Truth Social post {row.get('post_id', '')}".strip()
            payload = ingest_raw_news(
                conn,
                config,
                source_name=f"Truth Social @{account}",
                title=title,
                text=text or title,
                url=url,
                published_at_utc=row.get("post_time_utc") or None,
                raw_payload=json.dumps(row, ensure_ascii=False),
                source_type="social",
                parser_type="truthsocial_browser_collector",
            )
            if payload.get("status") == "candidate_stage1":
                imported += 1
        conn.commit()
    print(json.dumps({"xlsx": str(args.xlsx), "rows": len(rows), "candidate_rows_imported": imported}, ensure_ascii=False, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=DEFAULT_DB_PATH)
    parser.add_argument("--config", default=DEFAULT_CONFIG_PATH)
    sub = parser.add_subparsers(dest="command", required=True)

    sources_parser = sub.add_parser("collect-sources")
    sources_parser.add_argument("--input", type=Path, default=INPUT_XLSX)
    sources_parser.add_argument("--source-regex", default="")
    sources_parser.add_argument("--days", type=int, default=7)
    sources_parser.add_argument("--limit-sources", type=int, default=20)
    sources_parser.add_argument("--timeout", type=float, default=15.0)

    truth_parser = sub.add_parser("import-truthsocial-xlsx")
    truth_parser.add_argument("--xlsx", type=Path, default=runtime_file("truthsocial_realDonaldTrump_posts_test.xlsx"))

    args = parser.parse_args()
    if args.command == "collect-sources":
        collect_sources(args)
    elif args.command == "import-truthsocial-xlsx":
        import_truthsocial_xlsx(args)


if __name__ == "__main__":
    main()
