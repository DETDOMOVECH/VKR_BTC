"""Local storage foundation for the BTC news/event pipeline.

The prototype uses SQLite so it can run locally without a database server. The
table model is intentionally close to the future PostgreSQL service:

raw_news -> normalized_news -> candidate_events -> llm_evaluations
                                      -> strategy_signals -> paper_trades
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from btc_news_event_12h_backtest import read_xlsx_first_sheet
from project_paths import runtime_file


DEFAULT_DB_PATH = str(runtime_file("btc_news_pipeline.sqlite"))
DEFAULT_CONFIG_PATH = "news_pipeline_config.json"
DEFAULT_SOURCE_REGISTRY_PATH = str(runtime_file("btc_source_registry_expanded.xlsx"))


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    source_type TEXT NOT NULL DEFAULT 'unknown',
    base_url TEXT,
    parser_type TEXT NOT NULL DEFAULT 'unknown',
    poll_interval_sec INTEGER NOT NULL DEFAULT 300,
    enabled INTEGER NOT NULL DEFAULT 1,
    priority INTEGER NOT NULL DEFAULT 100,
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL,
    last_fetch_at_utc TEXT,
    last_status TEXT,
    last_error TEXT
);

CREATE TABLE IF NOT EXISTS raw_news (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id INTEGER NOT NULL REFERENCES sources(id),
    source_name TEXT NOT NULL,
    url TEXT,
    canonical_url TEXT,
    title TEXT,
    published_at_utc TEXT,
    fetched_at_utc TEXT NOT NULL,
    language TEXT,
    raw_payload TEXT,
    raw_payload_retention_until_utc TEXT,
    title_hash TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'raw',
    reject_stage TEXT,
    reject_reason TEXT,
    created_at_utc TEXT NOT NULL,
    UNIQUE(source_id, content_hash)
);

CREATE INDEX IF NOT EXISTS idx_raw_news_source_time ON raw_news(source_id, fetched_at_utc);
CREATE INDEX IF NOT EXISTS idx_raw_news_status ON raw_news(status);
CREATE INDEX IF NOT EXISTS idx_raw_news_url ON raw_news(canonical_url);

CREATE TABLE IF NOT EXISTS rejected_news_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    raw_news_id INTEGER REFERENCES raw_news(id),
    source_id INTEGER REFERENCES sources(id),
    source_name TEXT,
    url TEXT,
    title TEXT,
    fetched_at_utc TEXT NOT NULL,
    reject_stage TEXT NOT NULL,
    reject_reason TEXT NOT NULL,
    lightweight_hash TEXT NOT NULL,
    created_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_rejected_news_log_time ON rejected_news_log(created_at_utc);

CREATE TABLE IF NOT EXISTS normalized_news (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    raw_news_id INTEGER NOT NULL UNIQUE REFERENCES raw_news(id),
    source_id INTEGER NOT NULL REFERENCES sources(id),
    source_name TEXT NOT NULL,
    canonical_url TEXT,
    title TEXT NOT NULL,
    text TEXT NOT NULL,
    summary TEXT,
    published_at_utc TEXT,
    fetched_at_utc TEXT NOT NULL,
    language TEXT,
    title_hash TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    market_tags_json TEXT NOT NULL DEFAULT '[]',
    stage1_score INTEGER NOT NULL DEFAULT 0,
    is_candidate INTEGER NOT NULL DEFAULT 0,
    created_at_utc TEXT NOT NULL,
    UNIQUE(source_id, content_hash)
);

CREATE INDEX IF NOT EXISTS idx_normalized_news_candidate ON normalized_news(is_candidate, published_at_utc);
CREATE INDEX IF NOT EXISTS idx_normalized_news_hash ON normalized_news(content_hash);

CREATE TABLE IF NOT EXISTS candidate_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    normalized_news_id INTEGER NOT NULL UNIQUE REFERENCES normalized_news(id),
    asset TEXT NOT NULL DEFAULT 'BTC',
    event_title TEXT NOT NULL,
    event_type TEXT NOT NULL DEFAULT 'unknown',
    event_time_utc TEXT NOT NULL,
    candidate_score INTEGER NOT NULL DEFAULT 0,
    detection_reason TEXT,
    status TEXT NOT NULL DEFAULT 'new',
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_candidate_events_time ON candidate_events(event_time_utc);
CREATE INDEX IF NOT EXISTS idx_candidate_events_status ON candidate_events(status);

CREATE TABLE IF NOT EXISTS llm_evaluations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_event_id INTEGER NOT NULL REFERENCES candidate_events(id),
    model TEXT NOT NULL,
    evaluated_at_utc TEXT NOT NULL,
    btc_relevance REAL,
    direction TEXT,
    confidence REAL,
    should_trade INTEGER,
    strategy_mask_json TEXT NOT NULL DEFAULT '[]',
    event_type TEXT,
    reasoning TEXT,
    similar_event_ids_json TEXT NOT NULL DEFAULT '[]',
    raw_response_json TEXT,
    created_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_llm_evaluations_event ON llm_evaluations(candidate_event_id);

CREATE TABLE IF NOT EXISTS historical_matches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_event_id INTEGER NOT NULL REFERENCES candidate_events(id),
    llm_evaluation_id INTEGER REFERENCES llm_evaluations(id),
    historical_rank INTEGER,
    historical_event_id TEXT,
    historical_event_time_utc TEXT,
    historical_event TEXT,
    historical_source_url TEXT,
    historical_signal TEXT,
    similarity_score REAL,
    strategy_results_json TEXT,
    created_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS strategy_configs (
    strategy_id TEXT PRIMARY KEY,
    active INTEGER NOT NULL DEFAULT 1,
    entry_delay_minutes INTEGER NOT NULL DEFAULT 0,
    sl_pct REAL NOT NULL,
    trailing_pct REAL NOT NULL,
    breakeven_trigger_pct REAL NOT NULL,
    max_hold_hours REAL NOT NULL DEFAULT 12,
    description TEXT,
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS strategy_signals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_event_id INTEGER NOT NULL REFERENCES candidate_events(id),
    llm_evaluation_id INTEGER REFERENCES llm_evaluations(id),
    strategy_id TEXT NOT NULL REFERENCES strategy_configs(strategy_id),
    signal_time_utc TEXT NOT NULL,
    planned_entry_time_utc TEXT NOT NULL,
    direction TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'paper_pending',
    reason TEXT,
    llm_confidence REAL,
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_strategy_signals_status ON strategy_signals(status, planned_entry_time_utc);

CREATE TABLE IF NOT EXISTS paper_trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    strategy_signal_id INTEGER NOT NULL UNIQUE REFERENCES strategy_signals(id),
    strategy_id TEXT NOT NULL REFERENCES strategy_configs(strategy_id),
    direction TEXT NOT NULL,
    entry_time_utc TEXT,
    entry_price REAL,
    exit_time_utc TEXT,
    exit_price REAL,
    pnl_pct REAL,
    exit_reason TEXT,
    status TEXT NOT NULL DEFAULT 'open',
    max_favorable_pct REAL,
    max_adverse_pct REAL,
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_paper_trades_strategy ON paper_trades(strategy_id, entry_time_utc);
CREATE INDEX IF NOT EXISTS idx_paper_trades_status ON paper_trades(status);

CREATE TABLE IF NOT EXISTS source_health (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id INTEGER NOT NULL REFERENCES sources(id),
    checked_at_utc TEXT NOT NULL,
    status TEXT NOT NULL,
    items_seen INTEGER NOT NULL DEFAULT 0,
    items_ingested INTEGER NOT NULL DEFAULT 0,
    error TEXT
);

CREATE INDEX IF NOT EXISTS idx_source_health_time ON source_health(source_id, checked_at_utc);

CREATE TABLE IF NOT EXISTS cleanup_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at_utc TEXT NOT NULL,
    finished_at_utc TEXT NOT NULL,
    raw_payloads_cleared INTEGER NOT NULL DEFAULT 0,
    rejected_logs_deleted INTEGER NOT NULL DEFAULT 0,
    notes TEXT
);
"""


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    cleaned = value.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def iso_dt(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def stable_hash(*parts: Any) -> str:
    payload = "\n".join("" if part is None else str(part).strip().lower() for part in parts)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def load_config(path: str | Path = DEFAULT_CONFIG_PATH) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def connect(db_path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(db_path: str | Path, config: dict[str, Any]) -> None:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    with connect(db_path) as conn:
        conn.executescript(SCHEMA_SQL)
        seed_strategy_configs(conn, config)


def seed_strategy_configs(conn: sqlite3.Connection, config: dict[str, Any]) -> None:
    now = utc_now()
    for strategy in config.get("strategies", []):
        conn.execute(
            """
            INSERT INTO strategy_configs (
                strategy_id, active, entry_delay_minutes, sl_pct, trailing_pct,
                breakeven_trigger_pct, max_hold_hours, description,
                created_at_utc, updated_at_utc
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(strategy_id) DO UPDATE SET
                active = excluded.active,
                entry_delay_minutes = excluded.entry_delay_minutes,
                sl_pct = excluded.sl_pct,
                trailing_pct = excluded.trailing_pct,
                breakeven_trigger_pct = excluded.breakeven_trigger_pct,
                max_hold_hours = excluded.max_hold_hours,
                description = excluded.description,
                updated_at_utc = excluded.updated_at_utc
            """,
            (
                strategy["strategy_id"],
                int(bool(strategy.get("active", True))),
                int(strategy.get("entry_delay_minutes", 0)),
                float(strategy["sl_pct"]),
                float(strategy["trailing_pct"]),
                float(strategy["breakeven_trigger_pct"]),
                float(strategy.get("max_hold_hours", 12)),
                strategy.get("description", ""),
                now,
                now,
            ),
        )
    conn.commit()


def upsert_source(
    conn: sqlite3.Connection,
    name: str,
    source_type: str = "unknown",
    base_url: str = "",
    parser_type: str = "unknown",
    poll_interval_sec: int = 300,
    enabled: bool = True,
    priority: int = 100,
) -> int:
    now = utc_now()
    conn.execute(
        """
        INSERT INTO sources (
            name, source_type, base_url, parser_type, poll_interval_sec,
            enabled, priority, created_at_utc, updated_at_utc
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(name) DO UPDATE SET
            source_type = excluded.source_type,
            base_url = excluded.base_url,
            parser_type = excluded.parser_type,
            poll_interval_sec = excluded.poll_interval_sec,
            enabled = excluded.enabled,
            priority = excluded.priority,
            updated_at_utc = excluded.updated_at_utc
        """,
        (name, source_type, base_url, parser_type, poll_interval_sec, int(enabled), priority, now, now),
    )
    row = conn.execute("SELECT id FROM sources WHERE name = ?", (name,)).fetchone()
    return int(row["id"])


def keyword_filter(title: str, text: str, config: dict[str, Any]) -> tuple[bool, int, list[str], str]:
    stage_config = config.get("stage1_filter", {})
    haystack = f"{title}\n{text}".lower()
    hard_rejects = [kw for kw in stage_config.get("hard_reject_keywords", []) if kw.lower() in haystack]
    if hard_rejects:
        return False, 0, hard_rejects, "hard_reject_keyword"

    keywords = stage_config.get("asset_keywords", []) + stage_config.get("macro_keywords", [])
    hits = sorted({kw for kw in keywords if kw.lower() in haystack})
    min_hits = int(stage_config.get("min_keyword_hits", 1))
    if len(hits) >= min_hits:
        return True, len(hits), hits, "keyword_match"
    return False, len(hits), hits, "not_market_relevant"


def ingest_raw_news(
    conn: sqlite3.Connection,
    config: dict[str, Any],
    source_name: str,
    title: str,
    text: str,
    url: str = "",
    published_at_utc: str | None = None,
    raw_payload: str | None = None,
    source_type: str = "unknown",
    parser_type: str = "manual_or_test",
) -> dict[str, Any]:
    now = utc_now()
    source_id = upsert_source(conn, source_name, source_type=source_type, base_url=url, parser_type=parser_type)
    content_hash = stable_hash(source_name, url, title, text[:2000])
    title_hash = stable_hash(title)

    candidate, score, tags, reason = keyword_filter(title, text, config)
    retention_days = config.get("storage", {}).get("raw_retention_days_candidate" if candidate else "raw_retention_days_rejected", 7)
    retention_until = iso_dt(datetime.now(timezone.utc) + timedelta(days=int(retention_days)))
    status = "candidate_stage1" if candidate else "rejected_stage1"

    conn.execute(
        """
        INSERT OR IGNORE INTO raw_news (
            source_id, source_name, url, canonical_url, title, published_at_utc,
            fetched_at_utc, language, raw_payload, raw_payload_retention_until_utc,
            title_hash, content_hash, status, reject_stage, reject_reason,
            created_at_utc
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            source_id,
            source_name,
            url,
            url,
            title,
            published_at_utc,
            now,
            "en",
            raw_payload if raw_payload is not None else text,
            retention_until,
            title_hash,
            content_hash,
            status,
            "" if candidate else "stage1",
            "" if candidate else reason,
            now,
        ),
    )
    raw_row = conn.execute(
        "SELECT id FROM raw_news WHERE source_id = ? AND content_hash = ?",
        (source_id, content_hash),
    ).fetchone()
    raw_news_id = int(raw_row["id"])

    if candidate:
        conn.execute(
            """
            INSERT OR IGNORE INTO normalized_news (
                raw_news_id, source_id, source_name, canonical_url, title, text,
                summary, published_at_utc, fetched_at_utc, language, title_hash,
                content_hash, market_tags_json, stage1_score, is_candidate,
                created_at_utc
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                raw_news_id,
                source_id,
                source_name,
                url,
                title,
                text,
                "",
                published_at_utc or now,
                now,
                "en",
                title_hash,
                content_hash,
                json.dumps(tags, ensure_ascii=False),
                score,
                1,
                now,
            ),
        )
        normalized_id = conn.execute(
            "SELECT id FROM normalized_news WHERE raw_news_id = ?",
            (raw_news_id,),
        ).fetchone()["id"]
        conn.execute(
            """
            INSERT OR IGNORE INTO candidate_events (
                normalized_news_id, asset, event_title, event_type, event_time_utc,
                candidate_score, detection_reason, status, created_at_utc, updated_at_utc
            )
            VALUES (?, 'BTC', ?, 'unknown', ?, ?, ?, 'new', ?, ?)
            """,
            (normalized_id, title, published_at_utc or now, score, f"{reason}: {', '.join(tags[:8])}", now, now),
        )
    else:
        conn.execute(
            """
            INSERT INTO rejected_news_log (
                raw_news_id, source_id, source_name, url, title, fetched_at_utc,
                reject_stage, reject_reason, lightweight_hash, created_at_utc
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (raw_news_id, source_id, source_name, url, title, now, "stage1", reason, stable_hash(source_name, url, title), now),
        )

    conn.commit()
    return {
        "raw_news_id": raw_news_id,
        "source_id": source_id,
        "status": status,
        "stage1_score": score,
        "market_tags": tags,
        "reason": reason,
    }


def cleanup_retention(conn: sqlite3.Connection, config: dict[str, Any]) -> dict[str, int]:
    started = utc_now()
    now = utc_now()
    raw_cursor = conn.execute(
        """
        UPDATE raw_news
        SET raw_payload = NULL
        WHERE raw_payload IS NOT NULL
          AND raw_payload_retention_until_utc IS NOT NULL
          AND raw_payload_retention_until_utc < ?
        """,
        (now,),
    )
    rejected_days = int(config.get("storage", {}).get("rejected_log_retention_days", 30))
    cutoff = iso_dt(datetime.now(timezone.utc) - timedelta(days=rejected_days))
    reject_cursor = conn.execute("DELETE FROM rejected_news_log WHERE created_at_utc < ?", (cutoff,))
    finished = utc_now()
    conn.execute(
        """
        INSERT INTO cleanup_runs (
            started_at_utc, finished_at_utc, raw_payloads_cleared,
            rejected_logs_deleted, notes
        )
        VALUES (?, ?, ?, ?, ?)
        """,
        (started, finished, raw_cursor.rowcount, reject_cursor.rowcount, "retention cleanup"),
    )
    conn.commit()
    return {"raw_payloads_cleared": raw_cursor.rowcount, "rejected_logs_deleted": reject_cursor.rowcount}


def stats(conn: sqlite3.Connection) -> dict[str, Any]:
    tables = [
        "sources",
        "raw_news",
        "rejected_news_log",
        "normalized_news",
        "candidate_events",
        "llm_evaluations",
        "strategy_configs",
        "strategy_signals",
        "paper_trades",
    ]
    result: dict[str, Any] = {}
    for table in tables:
        result[table] = conn.execute(f"SELECT COUNT(*) AS c FROM {table}").fetchone()["c"]
    result["raw_status"] = {
        row["status"]: row["c"]
        for row in conn.execute("SELECT status, COUNT(*) AS c FROM raw_news GROUP BY status").fetchall()
    }
    return result


def ingest_demo(conn: sqlite3.Connection, config: dict[str, Any]) -> None:
    samples = [
        {
            "source_name": "Demo CNBC",
            "source_type": "news",
            "title": "Bitcoin jumps as traders reassess Fed rate-cut path",
            "text": "Bitcoin moved higher after macro traders reacted to Federal Reserve rate expectations and ETF inflows.",
            "url": "https://example.com/demo/bitcoin-fed",
            "published_at_utc": "2026-05-17T00:00:00Z",
        },
        {
            "source_name": "Demo Lifestyle",
            "source_type": "news",
            "title": "A movie review with no market relevance",
            "text": "This article is about a movie review and celebrity interviews.",
            "url": "https://example.com/demo/movie-review",
            "published_at_utc": "2026-05-17T00:05:00Z",
        },
    ]
    for sample in samples:
        print(ingest_raw_news(conn, config, **sample))


def first_present(row: dict[str, Any], names: list[str], default: str = "") -> str:
    for name in names:
        value = row.get(name, "")
        if str(value).strip():
            return str(value).strip()
    return default


def import_sources_from_xlsx(conn: sqlite3.Connection, path: str | Path) -> dict[str, int]:
    rows = read_xlsx_first_sheet(Path(path))
    imported = 0
    skipped = 0
    for row in rows:
        name = first_present(row, ["source", "source_name", "name", "Source", "Source Name"])
        base_url = first_present(row, ["url", "base_url", "source_url", "rss_url", "endpoint_seed", "URL", "Base URL"])
        domain = first_present(row, ["domain", "Domain"])
        if not base_url and domain:
            base_url = domain if domain.startswith("http") else f"https://{domain}"
        source_type = first_present(row, ["source_type", "type", "category", "Source Type"], "unknown")
        parser_type = first_present(row, ["parser_type", "parser_mode", "parser", "monitor_method", "access_method", "Parser Type"], "unknown")
        priority_raw = first_present(row, ["priority", "Priority"], "P3").upper()
        priority = 100
        if priority_raw.startswith("P") and priority_raw[1:].isdigit():
            priority = int(priority_raw[1:]) * 10
        if not name and base_url:
            name = base_url
        if not name:
            skipped += 1
            continue
        upsert_source(
            conn,
            name=name,
            source_type=source_type or "unknown",
            base_url=base_url,
            parser_type=parser_type or "unknown",
            poll_interval_sec=300,
            enabled=True,
            priority=priority,
        )
        imported += 1
    conn.commit()
    return {"imported_or_updated": imported, "skipped": skipped}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=DEFAULT_DB_PATH)
    parser.add_argument("--config", default=DEFAULT_CONFIG_PATH)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init")
    sub.add_parser("stats")
    sub.add_parser("ingest-demo")
    sub.add_parser("cleanup")
    import_parser = sub.add_parser("import-sources")
    import_parser.add_argument("--xlsx", default=DEFAULT_SOURCE_REGISTRY_PATH)
    args = parser.parse_args()

    config = load_config(args.config)
    if args.command == "init":
        init_db(args.db, config)
        print(f"initialized {args.db}")
        return

    with connect(args.db) as conn:
        if args.command == "stats":
            print(json.dumps(stats(conn), ensure_ascii=False, indent=2))
        elif args.command == "ingest-demo":
            ingest_demo(conn, config)
        elif args.command == "cleanup":
            print(json.dumps(cleanup_retention(conn, config), ensure_ascii=False, indent=2))
        elif args.command == "import-sources":
            print(json.dumps(import_sources_from_xlsx(conn, args.xlsx), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
