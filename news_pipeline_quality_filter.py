"""Quality-gate candidate events before paper/live trading.

This step keeps an audit trail. It does not delete rows; it marks low-quality
candidate events and cancels their pending strategy signals.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

import xlsxwriter

from news_pipeline_storage import DEFAULT_DB_PATH, connect, utc_now
from project_paths import runtime_file


DEFAULT_OUTPUT = str(runtime_file("btc_news_pipeline_quality_review.xlsx"))

QUALITY_SCHEMA = """
CREATE TABLE IF NOT EXISTS quality_reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_event_id INTEGER NOT NULL UNIQUE REFERENCES candidate_events(id),
    reviewed_at_utc TEXT NOT NULL,
    quality_status TEXT NOT NULL,
    flags_json TEXT NOT NULL,
    notes TEXT
);
"""

POSTHOC_PRICE_RE = re.compile(
    r"\b(bitcoin|btc|crypto|ether|ethereum)\b.{0,40}\b(jumps?|jumped|rises?|rose|falls?|fell|drops?|dropped|"
    r"surges?|surged|rall(?:y|ies|ied)|slumps?|slumped|tumbles?|tumbled|moves?\s+(?:higher|lower)|"
    r"trades?\s+(?:higher|lower))\b.{0,50}\b(as|after|amid|on|because|following|due)\b",
    re.I,
)

MACRO_TERMS_RE = re.compile(r"\b(fed|fomc|federal reserve|rate|interest|cpi|inflation|nfp|payroll|gdp|ppi|pce)\b", re.I)
COMMENTARY_RE = re.compile(
    r"\b(why|what|how|analysis|opinion|markets?\s+react|traders?\s+reassess|comes?\s+into|facing|"
    r"what\s+to\s+expect|could|may|might)\b",
    re.I,
)
PRIMARY_MACRO_SOURCES_RE = re.compile(r"\b(federal reserve|fomc|bureau|bea|bls|treasury|sec|cftc)\b", re.I)
DEMO_SOURCE_RE = re.compile(r"\bdemo\b", re.I)


def candidate_rows(conn) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT
            ce.id AS candidate_event_id,
            ce.event_title,
            ce.status,
            ce.event_type,
            nn.source_name,
            nn.canonical_url,
            nn.title_hash,
            le.should_trade,
            le.direction,
            le.confidence,
            COUNT(ss.id) AS signal_count
        FROM candidate_events ce
        JOIN normalized_news nn ON nn.id = ce.normalized_news_id
        LEFT JOIN llm_evaluations le ON le.candidate_event_id = ce.id
        LEFT JOIN strategy_signals ss ON ss.candidate_event_id = ce.id
        GROUP BY ce.id
        ORDER BY ce.id
        """
    ).fetchall()
    return [dict(row) for row in rows]


def duplicate_ids(rows: list[dict[str, Any]]) -> set[int]:
    first_by_hash: dict[str, int] = {}
    duplicates: set[int] = set()
    for row in sorted(rows, key=lambda item: item["candidate_event_id"]):
        title_hash = row.get("title_hash") or ""
        if not title_hash:
            continue
        if title_hash in first_by_hash:
            duplicates.add(int(row["candidate_event_id"]))
        else:
            first_by_hash[title_hash] = int(row["candidate_event_id"])
    return duplicates


def quality_flags(row: dict[str, Any], duplicate_set: set[int]) -> list[str]:
    title = row.get("event_title") or ""
    source = row.get("source_name") or ""
    flags: list[str] = []
    if DEMO_SOURCE_RE.search(source):
        flags.append("demo_source")
    if POSTHOC_PRICE_RE.search(title):
        flags.append("posthoc_price_commentary")
    if int(row["candidate_event_id"]) in duplicate_set:
        flags.append("duplicate_title_hash")
    if MACRO_TERMS_RE.search(title) and COMMENTARY_RE.search(title) and not PRIMARY_MACRO_SOURCES_RE.search(source):
        flags.append("secondary_macro_commentary_not_primary_release")
    return flags


def apply_quality(conn, rows: list[dict[str, Any]], dry_run: bool = False) -> list[dict[str, Any]]:
    conn.execute(QUALITY_SCHEMA)
    dupes = duplicate_ids(rows)
    now = utc_now()
    output: list[dict[str, Any]] = []
    for row in rows:
        flags = quality_flags(row, dupes)
        quality_status = "rejected_quality" if flags else "accepted_quality"
        notes = "; ".join(flags) if flags else "passed_quality_gate"
        out = {
            **row,
            "quality_status": quality_status,
            "quality_flags": ",".join(flags),
            "signals_action": "cancel_pending" if flags and row.get("signal_count", 0) else "",
        }
        output.append(out)
        if dry_run:
            continue
        conn.execute(
            """
            INSERT INTO quality_reviews (
                candidate_event_id, reviewed_at_utc, quality_status, flags_json, notes
            )
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(candidate_event_id) DO UPDATE SET
                reviewed_at_utc = excluded.reviewed_at_utc,
                quality_status = excluded.quality_status,
                flags_json = excluded.flags_json,
                notes = excluded.notes
            """,
            (row["candidate_event_id"], now, quality_status, json.dumps(flags, ensure_ascii=False), notes),
        )
        conn.execute(
            "UPDATE candidate_events SET status = ?, updated_at_utc = ? WHERE id = ?",
            (quality_status, now, row["candidate_event_id"]),
        )
        if flags:
            conn.execute(
                """
                UPDATE strategy_signals
                SET status = 'canceled_quality_filter', updated_at_utc = ?
                WHERE candidate_event_id = ?
                  AND status IN ('paper_pending', 'new', 'pending')
                """,
                (now, row["candidate_event_id"]),
            )
    if not dry_run:
        conn.commit()
    return output


def write_report(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook = xlsxwriter.Workbook(str(path))
    worksheet = workbook.add_worksheet("quality_review")
    header_fmt = workbook.add_format({"bold": True, "bg_color": "#D9EAF7", "border": 1})
    wrap_fmt = workbook.add_format({"text_wrap": True, "valign": "top"})
    columns = [
        "candidate_event_id",
        "quality_status",
        "quality_flags",
        "signals_action",
        "event_title",
        "source_name",
        "canonical_url",
        "should_trade",
        "direction",
        "confidence",
        "signal_count",
        "status",
    ]
    for col_idx, column in enumerate(columns):
        worksheet.write(0, col_idx, column, header_fmt)
    for row_idx, row in enumerate(rows, start=1):
        for col_idx, column in enumerate(columns):
            value = row.get(column, "")
            worksheet.write(row_idx, col_idx, value, wrap_fmt if column in {"event_title", "canonical_url", "quality_flags"} else None)
    worksheet.freeze_panes(1, 0)
    worksheet.autofilter(0, 0, max(1, len(rows)), len(columns) - 1)
    for idx, column in enumerate(columns):
        width = 16
        if column in {"event_title", "canonical_url"}:
            width = 60
        elif column in {"quality_flags", "source_name"}:
            width = 34
        worksheet.set_column(idx, idx, width)
    workbook.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=DEFAULT_DB_PATH)
    parser.add_argument("--output", default=DEFAULT_OUTPUT)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    with connect(args.db) as conn:
        rows = apply_quality(conn, candidate_rows(conn), args.dry_run)
    write_report(Path(args.output), rows)
    summary = {
        "reviewed": len(rows),
        "accepted": sum(1 for row in rows if row["quality_status"] == "accepted_quality"),
        "rejected": sum(1 for row in rows if row["quality_status"] == "rejected_quality"),
        "signals_to_cancel_or_canceled": sum(1 for row in rows if row["signals_action"]),
        "output": args.output,
        "dry_run": args.dry_run,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
