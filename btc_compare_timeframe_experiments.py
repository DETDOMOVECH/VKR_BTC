"""Build an Excel comparison of 15m and 1m BTC news-event risk experiments."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import xlsxwriter

from project_paths import runtime_file


COMPARE_COLUMNS = [
    "strategy_id",
    "hypothesis_group",
    "rank_15m",
    "rank_1m",
    "total_return_15m_pct",
    "total_return_1m_pct",
    "delta_return_1m_minus_15m",
    "profit_factor_15m",
    "profit_factor_1m",
    "delta_profit_factor",
    "positive_rate_15m_pct",
    "positive_rate_1m_pct",
    "delta_positive_rate",
    "max_drawdown_15m_pct",
    "max_drawdown_1m_pct",
    "delta_max_drawdown",
    "sl_exits_15m",
    "sl_exits_1m",
    "trailing_tp_exits_15m",
    "trailing_tp_exits_1m",
    "breakeven_exits_15m",
    "breakeven_exits_1m",
    "timeout_or_hold_exits_15m",
    "timeout_or_hold_exits_1m",
    "trades_15m",
    "trades_1m",
]

RANK_COLUMNS = [
    "rank",
    "timeframe",
    "strategy_id",
    "hypothesis_group",
    "trades",
    "positive_rate_pct",
    "nonnegative_rate_pct",
    "avg_pnl_pct",
    "profit_factor",
    "total_return_pct",
    "max_drawdown_pct",
    "sl_exits",
    "trailing_tp_exits",
    "breakeven_exits",
    "timeout_or_hold_exits",
]


def load_summary(path: Path) -> list[dict[str, Any]]:
    rows = json.loads(path.read_text(encoding="utf-8"))
    return [row for row in rows if row.get("sample_type") == "single_position_portfolio"]


def as_float(value: Any) -> float:
    if value == "" or value is None:
        return 0.0
    return float(value)


def build_comparison(rows_15m: list[dict[str, Any]], rows_1m: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_15m = {row["strategy_id"]: row for row in rows_15m}
    by_1m = {row["strategy_id"]: row for row in rows_1m}
    rank_15m = {row["strategy_id"]: idx for idx, row in enumerate(rows_15m, start=1)}
    rank_1m = {row["strategy_id"]: idx for idx, row in enumerate(rows_1m, start=1)}

    output: list[dict[str, Any]] = []
    for strategy_id in sorted(set(by_15m) & set(by_1m)):
        a = by_15m[strategy_id]
        b = by_1m[strategy_id]
        output.append(
            {
                "strategy_id": strategy_id,
                "hypothesis_group": b.get("hypothesis_group", ""),
                "rank_15m": rank_15m[strategy_id],
                "rank_1m": rank_1m[strategy_id],
                "total_return_15m_pct": a["total_return_pct"],
                "total_return_1m_pct": b["total_return_pct"],
                "delta_return_1m_minus_15m": b["total_return_pct"] - a["total_return_pct"],
                "profit_factor_15m": a["profit_factor"],
                "profit_factor_1m": b["profit_factor"],
                "delta_profit_factor": as_float(b["profit_factor"]) - as_float(a["profit_factor"]),
                "positive_rate_15m_pct": a["positive_rate_pct"],
                "positive_rate_1m_pct": b["positive_rate_pct"],
                "delta_positive_rate": b["positive_rate_pct"] - a["positive_rate_pct"],
                "max_drawdown_15m_pct": a["max_drawdown_pct"],
                "max_drawdown_1m_pct": b["max_drawdown_pct"],
                "delta_max_drawdown": b["max_drawdown_pct"] - a["max_drawdown_pct"],
                "sl_exits_15m": a["sl_exits"],
                "sl_exits_1m": b["sl_exits"],
                "trailing_tp_exits_15m": a["trailing_tp_exits"],
                "trailing_tp_exits_1m": b["trailing_tp_exits"],
                "breakeven_exits_15m": a["breakeven_exits"],
                "breakeven_exits_1m": b["breakeven_exits"],
                "timeout_or_hold_exits_15m": a["timeout_or_hold_exits"],
                "timeout_or_hold_exits_1m": b["timeout_or_hold_exits"],
                "trades_15m": a["trades"],
                "trades_1m": b["trades"],
            }
        )
    output.sort(key=lambda row: row["total_return_1m_pct"], reverse=True)
    return output


def rank_rows(rows: list[dict[str, Any]], timeframe: str) -> list[dict[str, Any]]:
    output = []
    for idx, row in enumerate(rows, start=1):
        output.append({column: row.get(column, "") for column in RANK_COLUMNS} | {"rank": idx, "timeframe": timeframe})
    return output


def write_sheet(workbook: xlsxwriter.Workbook, name: str, rows: list[dict[str, Any]], columns: list[str]) -> None:
    worksheet = workbook.add_worksheet(name[:31])
    header_fmt = workbook.add_format({"bold": True, "bg_color": "#D9EAF7", "border": 1})
    num_fmt = workbook.add_format({"num_format": "0.000"})
    for col_idx, column in enumerate(columns):
        worksheet.write(0, col_idx, column, header_fmt)
    for row_idx, row in enumerate(rows, start=1):
        for col_idx, column in enumerate(columns):
            value = row.get(column, "")
            if isinstance(value, (int, float)) and value != "":
                worksheet.write_number(row_idx, col_idx, float(value), num_fmt)
            else:
                worksheet.write(row_idx, col_idx, value)
    worksheet.freeze_panes(1, 0)
    if rows:
        worksheet.autofilter(0, 0, len(rows), len(columns) - 1)
    for col_idx, column in enumerate(columns):
        width = 14
        if column == "strategy_id":
            width = 38
        elif column == "hypothesis_group":
            width = 22
        worksheet.set_column(col_idx, col_idx, width)


def write_methodology(workbook: xlsxwriter.Workbook) -> None:
    worksheet = workbook.add_worksheet("methodology")
    bold = workbook.add_format({"bold": True})
    wrap = workbook.add_format({"text_wrap": True, "valign": "top"})
    rows = [
        ("goal", "Compare identical risk-management variants on 15m vs 1m Binance BTCUSDT candles."),
        ("why_1m", "For stop/trailing strategies, 15m OHLC does not reveal intrabar order. 1m bars reduce this ambiguity."),
        ("sample", "Only linked events with source_url/news_time_utc are used; signal remains oracle/proxy from dataset."),
        ("portfolio", "single_position_portfolio only; overlapping trades are skipped."),
        ("interpretation", "If a strategy improves on 1m, the 15m result was likely distorted by coarse candle ordering and early stop handling."),
    ]
    for row_idx, (key, value) in enumerate(rows):
        worksheet.write(row_idx, 0, key, bold)
        worksheet.write(row_idx, 1, value, wrap)
    worksheet.set_column(0, 0, 20)
    worksheet.set_column(1, 1, 115)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--summary-15m", default=str(runtime_file("btc_news_event_risk_management_experiment_15m.summary.json")))
    parser.add_argument("--summary-1m", default=str(runtime_file("btc_news_event_risk_management_experiment_1m.summary.json")))
    parser.add_argument("--output", default=str(runtime_file("btc_news_event_timeframe_comparison_15m_vs_1m.xlsx")))
    args = parser.parse_args()

    rows_15m = load_summary(Path(args.summary_15m))
    rows_1m = load_summary(Path(args.summary_1m))
    comparison = build_comparison(rows_15m, rows_1m)

    workbook = xlsxwriter.Workbook(args.output)
    write_sheet(workbook, "comparison_15m_vs_1m", comparison, COMPARE_COLUMNS)
    write_sheet(workbook, "ranking_1m", rank_rows(rows_1m, "1m"), RANK_COLUMNS)
    write_sheet(workbook, "ranking_15m", rank_rows(rows_15m, "15m"), RANK_COLUMNS)
    write_methodology(workbook)
    workbook.close()
    print(f"wrote {args.output}")


if __name__ == "__main__":
    main()
