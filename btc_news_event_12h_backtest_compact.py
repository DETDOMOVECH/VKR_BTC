"""Create a compact, long-format workbook from the 12h news-event backtest."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import xlsxwriter

from btc_news_event_12h_backtest import (
    INTERVAL_MS,
    START_BALANCE,
    add_balances,
    ceil_to_interval_ms,
    prepare_linked_events,
    read_xlsx_first_sheet,
    select_non_overlapping,
    simulate_trade_breakeven,
    summarize,
)
from project_paths import runtime_file


COMPACT_COLUMNS = [
    "rank",
    "scenario",
    "breakeven_trigger_pct",
    "result",
    "success_binary",
    "pnl_pct",
    "outcome_engine",
    "exit_reason",
    "direction",
    "portfolio_selected",
    "news_time_utc",
    "entry_time_utc",
    "exit_time_utc",
    "hold_hours",
    "entry_price",
    "exit_price",
    "max_favorable_pct",
    "max_adverse_pct",
    "event_type",
    "event",
    "source",
    "source_url",
    "event_time_utc",
    "news_delay_minutes",
]

SUMMARY_COLUMNS = [
    "scenario",
    "sample_type",
    "breakeven_trigger_pct",
    "trades",
    "wins",
    "losses",
    "timeouts",
    "breakeven_exits",
    "win_rate_pct",
    "avg_pnl_pct",
    "median_pnl_pct",
    "profit_factor",
    "final_balance",
    "total_return_pct",
    "max_drawdown_pct",
]


def cache_key(symbol: str, interval: str, news_dt: Any, timeout_hours: float) -> str:
    interval_ms = INTERVAL_MS[interval]
    entry_start = ceil_to_interval_ms(news_dt, interval_ms)
    end_ms = entry_start + int(timeout_hours * 60 * 60 * 1000)
    return f"{symbol}:{interval}:{entry_start}:{end_ms}"


def success_fields(pnl_pct: float) -> dict[str, Any]:
    if pnl_pct > 0:
        return {"result": "SUCCESS", "success_binary": 1}
    if pnl_pct < 0:
        return {"result": "FAIL", "success_binary": 0}
    return {"result": "FLAT", "success_binary": ""}


def compact_trade(row: dict[str, Any], portfolio_selected: bool) -> dict[str, Any]:
    pnl_pct = float(row["pnl_pct"])
    output = {
        "rank": row.get("rank", ""),
        "scenario": row.get("scenario", ""),
        "breakeven_trigger_pct": row.get("breakeven_trigger_pct", ""),
        **success_fields(pnl_pct),
        "pnl_pct": pnl_pct,
        "outcome_engine": row.get("outcome", ""),
        "exit_reason": row.get("exit_reason", ""),
        "direction": row.get("direction", ""),
        "portfolio_selected": int(portfolio_selected),
        "news_time_utc": row.get("news_time_utc", ""),
        "entry_time_utc": row.get("entry_time_utc", ""),
        "exit_time_utc": row.get("exit_time_utc", ""),
        "hold_hours": row.get("hold_hours", ""),
        "entry_price": row.get("entry_price", ""),
        "exit_price": row.get("exit_price", ""),
        "max_favorable_pct": row.get("max_favorable_pct", ""),
        "max_adverse_pct": row.get("max_adverse_pct", ""),
        "event_type": row.get("event_type", ""),
        "event": row.get("event", ""),
        "source": row.get("source", ""),
        "source_url": row.get("source_url", ""),
        "event_time_utc": row.get("event_time_utc", ""),
        "news_delay_minutes": row.get("news_delay_minutes", ""),
    }
    return output


def write_sheet(workbook: xlsxwriter.Workbook, name: str, rows: list[dict[str, Any]], columns: list[str]) -> None:
    worksheet = workbook.add_worksheet(name[:31])
    header_fmt = workbook.add_format({"bold": True, "bg_color": "#D9EAF7", "border": 1})
    wrap_fmt = workbook.add_format({"text_wrap": True, "valign": "top"})
    num_fmt = workbook.add_format({"num_format": "0.000"})
    price_fmt = workbook.add_format({"num_format": "0.00"})
    url_fmt = workbook.add_format({"font_color": "blue", "underline": 1})

    for col_idx, column in enumerate(columns):
        worksheet.write(0, col_idx, column, header_fmt)

    for row_idx, row in enumerate(rows, start=1):
        for col_idx, column in enumerate(columns):
            value = row.get(column, "")
            if column == "source_url" and str(value).startswith("http"):
                worksheet.write_url(row_idx, col_idx, str(value), url_fmt, string=str(value)[:255])
            elif isinstance(value, (int, float)) and value != "":
                fmt = price_fmt if column in {"entry_price", "exit_price", "final_balance"} else num_fmt
                worksheet.write_number(row_idx, col_idx, float(value), fmt)
            else:
                fmt = wrap_fmt if column in {"event", "source_url"} else None
                worksheet.write(row_idx, col_idx, value, fmt)

    worksheet.freeze_panes(1, 0)
    if rows:
        worksheet.autofilter(0, 0, len(rows), len(columns) - 1)
    for col_idx, column in enumerate(columns):
        width = 14
        if column in {"event", "source_url"}:
            width = 55
        elif column.endswith("_utc"):
            width = 21
        elif column in {"event_type", "source", "exit_reason", "outcome_engine"}:
            width = 20
        worksheet.set_column(col_idx, col_idx, width)


def write_methodology(workbook: xlsxwriter.Workbook, args: argparse.Namespace, linked_events: int) -> None:
    worksheet = workbook.add_worksheet("methodology")
    bold = workbook.add_format({"bold": True})
    wrap = workbook.add_format({"text_wrap": True, "valign": "top"})
    rows = [
        ("format", "Compact long format: one row is one simulated event in one breakeven scenario."),
        ("main_sheet", f"events_main uses the primary breakeven scenario {args.primary_breakeven * 100:.1f}%."),
        ("linked_events", linked_events),
        ("entry_rule", "First 15m Binance BTCUSDT candle at or after news_time_utc."),
        ("trade_rules", "12h timeout, SL 0.7%, trailing 1.5%, no fees/slippage."),
        ("result_rule", "SUCCESS if pnl_pct > 0, FAIL if pnl_pct < 0, FLAT if pnl_pct == 0."),
        ("portfolio_selected", "1 means the event would be taken in the single-position portfolio; 0 means it overlaps a previous selected trade."),
        ("important_limit", "Signal direction is still an oracle/proxy label from the dataset, not a true live LLM classifier decision."),
    ]
    for row_idx, (key, value) in enumerate(rows):
        worksheet.write(row_idx, 0, key, bold)
        worksheet.write(row_idx, 1, value, wrap)
    worksheet.set_column(0, 0, 24)
    worksheet.set_column(1, 1, 110)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", default=str(runtime_file("btc_events_variant_2_recommended_multihorizon_enriched_sources.xlsx")))
    parser.add_argument("--cache-json", default=str(runtime_file("btc_news_event_12h_candle_cache.json")))
    parser.add_argument("--output", default=str(runtime_file("btc_news_event_12h_oracle_llm_backtest_compact.xlsx")))
    parser.add_argument("--symbol", default="BTCUSDT")
    parser.add_argument("--interval", default="15m")
    parser.add_argument("--timeout-hours", type=float, default=12.0)
    parser.add_argument("--sl-pct", type=float, default=0.007)
    parser.add_argument("--trailing-pct", type=float, default=0.015)
    parser.add_argument("--breakeven-triggers", type=float, nargs="+", default=[0.005, 0.008, 0.010])
    parser.add_argument("--primary-breakeven", type=float, default=0.010)
    args = parser.parse_args()

    input_path = Path(args.input)
    cache_path = Path(args.cache_json)
    output_path = Path(args.output)

    rows = read_xlsx_first_sheet(input_path)
    events, skipped = prepare_linked_events(rows)
    candle_cache = json.loads(cache_path.read_text(encoding="utf-8"))

    all_long_rows: list[dict[str, Any]] = []
    main_rows: list[dict[str, Any]] = []
    summary_rows: list[dict[str, Any]] = []

    for threshold in args.breakeven_triggers:
        scenario = f"breakeven_{threshold * 100:.1f}pct".replace(".", "p")
        raw_trades: list[dict[str, Any]] = []
        for event in events:
            key = cache_key(args.symbol, args.interval, event["_news_dt"], args.timeout_hours)
            candles = candle_cache.get(key, [])
            if not candles:
                continue
            clean_event = {k: v for k, v in event.items() if not k.startswith("_")}
            trade = simulate_trade_breakeven(candles, event["direction"], args.sl_pct, args.trailing_pct, threshold)
            raw_trades.append(
                {
                    "scenario": scenario,
                    "breakeven_trigger_pct": threshold * 100,
                    **clean_event,
                    **trade,
                }
            )

        selected = select_non_overlapping(raw_trades)
        selected_keys = {(row["rank"], row["entry_time_utc"], scenario) for row in selected}
        independent = add_balances([{**row, "sample_type": "independent_all_trades"} for row in raw_trades])
        portfolio = add_balances([{**row, "sample_type": "single_position_portfolio"} for row in selected])

        summary_rows.append(summarize(independent, scenario, "independent_all_trades", threshold))
        summary_rows.append(summarize(portfolio, scenario, "single_position_portfolio", threshold))

        for row in independent:
            compact = compact_trade(row, (row["rank"], row["entry_time_utc"], scenario) in selected_keys)
            all_long_rows.append(compact)
            if abs(threshold - args.primary_breakeven) < 1e-12:
                main_rows.append(compact)

    main_rows.sort(key=lambda row: (row["news_time_utc"], int(float(row["rank"]))))
    all_long_rows.sort(key=lambda row: (row["scenario"], row["news_time_utc"], int(float(row["rank"]))))

    workbook = xlsxwriter.Workbook(str(output_path))
    write_sheet(workbook, "events_main", main_rows, COMPACT_COLUMNS)
    write_sheet(workbook, "events_all_scenarios_long", all_long_rows, COMPACT_COLUMNS)
    write_sheet(workbook, "summary", summary_rows, SUMMARY_COLUMNS)
    write_sheet(workbook, "skipped_source_rows", skipped, sorted({key for row in skipped for key in row}))
    write_methodology(workbook, args, len(events))
    workbook.close()

    print(f"wrote {output_path}")
    print(f"events_main rows: {len(main_rows)}")
    print(f"events_all_scenarios_long rows: {len(all_long_rows)}")


if __name__ == "__main__":
    main()
