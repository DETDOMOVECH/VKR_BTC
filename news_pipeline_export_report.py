"""Export the current BTC news pipeline DB state to a compact Excel report."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import xlsxwriter

from news_pipeline_storage import DEFAULT_DB_PATH, connect, stats
from project_paths import runtime_file


DEFAULT_OUTPUT = str(runtime_file("btc_news_pipeline_llm_sample_report.xlsx"))


SHEETS = {
    "candidates": """
        SELECT
            ce.id AS candidate_event_id,
            ce.event_time_utc,
            ce.event_title,
            ce.event_type,
            ce.candidate_score,
            ce.detection_reason,
            nn.source_name,
            nn.canonical_url,
            nn.market_tags_json
        FROM candidate_events ce
        JOIN normalized_news nn ON nn.id = ce.normalized_news_id
        ORDER BY ce.event_time_utc DESC
    """,
    "llm_evaluations": """
        SELECT
            le.id AS evaluation_id,
            le.candidate_event_id,
            ce.event_title,
            nn.source_name,
            nn.canonical_url,
            le.model,
            le.evaluated_at_utc,
            le.btc_relevance,
            le.direction,
            le.confidence,
            le.should_trade,
            le.event_type,
            le.strategy_mask_json,
            le.similar_event_ids_json,
            le.reasoning
        FROM llm_evaluations le
        JOIN candidate_events ce ON ce.id = le.candidate_event_id
        JOIN normalized_news nn ON nn.id = ce.normalized_news_id
        ORDER BY le.evaluated_at_utc DESC, le.id DESC
    """,
    "strategy_signals": """
        SELECT
            ss.id AS strategy_signal_id,
            ss.candidate_event_id,
            ce.event_title,
            ss.strategy_id,
            ss.direction,
            ss.signal_time_utc,
            ss.planned_entry_time_utc,
            ss.status,
            ss.llm_confidence,
            ss.reason
        FROM strategy_signals ss
        JOIN candidate_events ce ON ce.id = ss.candidate_event_id
        ORDER BY ss.planned_entry_time_utc DESC
    """,
    "source_health": """
        SELECT
            sh.checked_at_utc,
            s.name AS source,
            s.source_type,
            sh.status,
            sh.items_seen,
            sh.items_ingested,
            sh.error
        FROM source_health sh
        JOIN sources s ON s.id = sh.source_id
        ORDER BY sh.checked_at_utc DESC
        LIMIT 200
    """,
    "recent_raw": """
        SELECT
            rn.id AS raw_news_id,
            rn.source_name,
            rn.title,
            rn.url,
            rn.published_at_utc,
            rn.fetched_at_utc,
            rn.status,
            rn.reject_reason
        FROM raw_news rn
        ORDER BY rn.id DESC
        LIMIT 200
    """,
}


def normalize_value(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, str):
        text = value
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            return text
        if isinstance(parsed, (list, dict)):
            return json.dumps(parsed, ensure_ascii=False)
    return value


def write_sheet(workbook: xlsxwriter.Workbook, name: str, rows: list[dict[str, Any]]) -> None:
    worksheet = workbook.add_worksheet(name[:31])
    header_fmt = workbook.add_format({"bold": True, "bg_color": "#D9EAF7", "border": 1})
    wrap_fmt = workbook.add_format({"text_wrap": True, "valign": "top"})
    num_fmt = workbook.add_format({"num_format": "0.000"})
    columns = list(rows[0].keys()) if rows else ["empty"]
    for col_idx, column in enumerate(columns):
        worksheet.write(0, col_idx, column, header_fmt)
    for row_idx, row in enumerate(rows, start=1):
        for col_idx, column in enumerate(columns):
            value = normalize_value(row.get(column, ""))
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                worksheet.write_number(row_idx, col_idx, float(value), num_fmt)
            else:
                worksheet.write(row_idx, col_idx, value, wrap_fmt if column in {"event_title", "reasoning", "title", "canonical_url", "url", "reason"} else None)
    worksheet.freeze_panes(1, 0)
    if rows:
        worksheet.autofilter(0, 0, len(rows), len(columns) - 1)
    for col_idx, column in enumerate(columns):
        width = 16
        if column in {"event_title", "title", "reasoning", "reason"}:
            width = 60
        elif column in {"canonical_url", "url"}:
            width = 55
        elif column.endswith("_utc"):
            width = 22
        elif column in {"strategy_id", "source_name", "source"}:
            width = 30
        worksheet.set_column(col_idx, col_idx, width)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=DEFAULT_DB_PATH)
    parser.add_argument("--output", default=DEFAULT_OUTPUT)
    args = parser.parse_args()

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with connect(args.db) as conn:
        workbook = xlsxwriter.Workbook(str(output))
        stat_rows = [{"metric": key, "value": json.dumps(value, ensure_ascii=False) if isinstance(value, dict) else value} for key, value in stats(conn).items()]
        write_sheet(workbook, "stats", stat_rows)
        for sheet, query in SHEETS.items():
            rows = [dict(row) for row in conn.execute(query).fetchall()]
            write_sheet(workbook, sheet, rows)
        workbook.close()
    print(f"wrote {output}")


if __name__ == "__main__":
    main()
