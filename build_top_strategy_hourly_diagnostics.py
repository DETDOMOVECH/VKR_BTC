"""Build 1m-only hourly diagnostics for the top strategies."""

from __future__ import annotations

import argparse
import math
import re
import statistics
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import xlsxwriter

from btc_news_event_12h_backtest import INTERVAL_MS, START_BALANCE, add_balances, iso_ms
from btc_news_event_risk_experiment import simulate_hold, simulate_variant, strategy_variants
from project_paths import runtime_file
from simulate_linked_events_1m_15m import (
    build_candle_map,
    dedupe_by_source_news,
    filter_source_quality,
    read_linked_events,
)


INPUT_EVENTS = runtime_file(
    "btc_events_rebuilt_impact_h8_abs4_with_trump_truthsocial_features_2026-06-12.xlsx"
)
INPUT_SIMULATION = runtime_file("linked_source_events_trading_simulation_1m_15m_2026-06-12.xlsx")
OUTPUT_WORKBOOK = runtime_file("top3_strategies_plus_hold8h_1m_hourly_diagnostics_2026-06-12.xlsx")

HOLD8_ID = "hold_8h_no_stop"
AGG_HOURS = 8
MINUTES_PER_HOUR = 60


BASE_COLUMNS = [
    "strategy_id",
    "strategy_rank_source",
    "rebuilt_rank",
    "event_time_utc",
    "news_time_utc",
    "source_quality",
    "event_type",
    "direction",
    "entry_delay_minutes",
    "simulation_window_hours",
    "entry_time_utc",
    "exit_time_utc",
    "exit_reason",
    "result",
    "pnl_pct",
    "pnl_if_hold_8h_pct",
    "pnl_gap_vs_hold8_pct",
    "entry_price",
    "exit_price",
    "exit_after_minutes",
    "exit_in_hour",
    "bars_used",
    "hold_hours",
    "max_favorable_pct",
    "max_adverse_pct",
    "directional_mfe_8h_pct",
    "directional_mae_8h_pct",
    "abs_max_8h_pct",
    "capture_vs_directional_mfe_pct",
    "capture_vs_abs_max_pct",
    "dataset_move_pct",
    "dataset_max_abs_change_horizon_pct",
    "dataset_impact_peak_change_pct",
    "event",
    "source",
    "source_url",
]


def pct_or_blank(value: float | None) -> float | str:
    return "" if value is None else value * 100


def minutes_to_bars(minutes: int | float, interval: str = "1m") -> int:
    return int(round(float(minutes) / (INTERVAL_MS[interval] / 60_000)))


def numeric(value: Any) -> float | None:
    try:
        as_float = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(as_float) or math.isinf(as_float):
        return None
    return as_float


def round_num(value: Any, digits: int = 6) -> Any:
    as_float = numeric(value)
    if as_float is None:
        return ""
    return round(as_float, digits)


def clean_sheet_name(strategy_id: str, index: int) -> str:
    short = re.sub(r"[^A-Za-z0-9_]+", "_", strategy_id)
    short = short.replace("entry_delay_", "delay_").replace("fixed_", "").replace("_sl1p5_tr1p5_be1p0", "")
    return f"{index:02d}_{short}"[:31]


def select_top_strategy_ids(simulation_path: Path) -> tuple[list[str], pd.DataFrame]:
    summary = pd.read_excel(simulation_path, sheet_name="summary_by_strategy")
    one_minute = summary[
        summary["timeframe"].eq("1m")
        & summary["sample_type"].eq("independent_all_trades")
        & ~summary["strategy_id"].astype(str).str.contains("control|diagnostic", regex=True)
    ].copy()
    one_minute = one_minute.sort_values("pl_sum_pct", ascending=False)
    selected = one_minute.head(3).copy()
    selected["selection_rank"] = range(1, len(selected) + 1)
    return selected["strategy_id"].tolist(), selected


def hold8_variant() -> dict[str, Any]:
    return {
        "strategy_id": HOLD8_ID,
        "hypothesis_group": "hold8_control",
        "mode": "hold8",
        "sl_pct": None,
        "trailing_pct": None,
        "breakeven_trigger_pct": None,
        "entry_delay_minutes": 0,
        "stop_warmup_minutes": 0,
        "note": "Control: enter on 1m candle after news_time_utc and hold 8 hours with no stop.",
    }


def get_variants(strategy_ids: list[str]) -> list[dict[str, Any]]:
    by_id = {variant["strategy_id"]: variant for variant in strategy_variants()}
    variants = [by_id[strategy_id] for strategy_id in strategy_ids]
    variants.append(hold8_variant())
    return variants


def direction_pnl(entry: float, price: float, direction: str) -> float:
    if direction == "LONG":
        return (price / entry - 1.0) * 100.0
    return (entry - price) / entry * 100.0


def aggregate_hour(
    candles: list[dict[str, Any]],
    hour_idx: int,
    entry_price: float,
    direction: str,
) -> dict[str, Any]:
    prefix = f"h{hour_idx:02d}"
    if not candles:
        return {
            f"{prefix}_open_time_utc": "",
            f"{prefix}_open": "",
            f"{prefix}_high": "",
            f"{prefix}_low": "",
            f"{prefix}_close": "",
            f"{prefix}_volume": "",
            f"{prefix}_close_pnl_if_exit_pct": "",
            f"{prefix}_price_up_pct": "",
            f"{prefix}_price_down_pct": "",
            f"{prefix}_dir_favorable_pct": "",
            f"{prefix}_dir_adverse_pct": "",
            f"{prefix}_abs_max_pct": "",
        }

    open_price = float(candles[0]["open"])
    close_price = float(candles[-1]["close"])
    high = max(float(candle["high"]) for candle in candles)
    low = min(float(candle["low"]) for candle in candles)
    volume = sum(float(candle.get("volume", 0.0)) for candle in candles)
    price_up = (high / entry_price - 1.0) * 100.0
    price_down = (low / entry_price - 1.0) * 100.0
    if direction == "LONG":
        favorable = price_up
        adverse = price_down
    else:
        favorable = (entry_price - low) / entry_price * 100.0
        adverse = (entry_price - high) / entry_price * 100.0

    return {
        f"{prefix}_open_time_utc": iso_ms(int(candles[0]["open_time"])),
        f"{prefix}_open": round_num(open_price, 2),
        f"{prefix}_high": round_num(high, 2),
        f"{prefix}_low": round_num(low, 2),
        f"{prefix}_close": round_num(close_price, 2),
        f"{prefix}_volume": round_num(volume, 6),
        f"{prefix}_close_pnl_if_exit_pct": round_num(direction_pnl(entry_price, close_price, direction)),
        f"{prefix}_price_up_pct": round_num(price_up),
        f"{prefix}_price_down_pct": round_num(price_down),
        f"{prefix}_dir_favorable_pct": round_num(favorable),
        f"{prefix}_dir_adverse_pct": round_num(adverse),
        f"{prefix}_abs_max_pct": round_num(max(abs(price_up), abs(price_down))),
    }


def hourly_columns() -> list[str]:
    columns: list[str] = []
    for hour_idx in range(1, AGG_HOURS + 1):
        prefix = f"h{hour_idx:02d}"
        columns.extend(
            [
                f"{prefix}_open_time_utc",
                f"{prefix}_open",
                f"{prefix}_high",
                f"{prefix}_low",
                f"{prefix}_close",
                f"{prefix}_volume",
                f"{prefix}_close_pnl_if_exit_pct",
                f"{prefix}_price_up_pct",
                f"{prefix}_price_down_pct",
                f"{prefix}_dir_favorable_pct",
                f"{prefix}_dir_adverse_pct",
                f"{prefix}_abs_max_pct",
            ]
        )
    return columns


def build_hourly_path(candles: list[dict[str, Any]], entry_offset_bars: int, entry_price: float, direction: str) -> dict[str, Any]:
    path = candles[entry_offset_bars : entry_offset_bars + AGG_HOURS * MINUTES_PER_HOUR]
    row: dict[str, Any] = {}
    for hour_idx in range(1, AGG_HOURS + 1):
        start = (hour_idx - 1) * MINUTES_PER_HOUR
        end = hour_idx * MINUTES_PER_HOUR
        row.update(aggregate_hour(path[start:end], hour_idx, entry_price, direction))
    return row


def path_stats(candles: list[dict[str, Any]], entry_offset_bars: int, entry_price: float, direction: str) -> dict[str, Any]:
    path = candles[entry_offset_bars : entry_offset_bars + AGG_HOURS * MINUTES_PER_HOUR]
    if not path:
        return {
            "pnl_if_hold_8h_pct": "",
            "directional_mfe_8h_pct": "",
            "directional_mae_8h_pct": "",
            "abs_max_8h_pct": "",
        }
    high = max(float(candle["high"]) for candle in path)
    low = min(float(candle["low"]) for candle in path)
    close = float(path[-1]["close"])
    price_up = (high / entry_price - 1.0) * 100.0
    price_down = (low / entry_price - 1.0) * 100.0
    if direction == "LONG":
        mfe = price_up
        mae = price_down
    else:
        mfe = (entry_price - low) / entry_price * 100.0
        mae = (entry_price - high) / entry_price * 100.0
    return {
        "pnl_if_hold_8h_pct": round_num(direction_pnl(entry_price, close, direction)),
        "directional_mfe_8h_pct": round_num(mfe),
        "directional_mae_8h_pct": round_num(mae),
        "abs_max_8h_pct": round_num(max(abs(price_up), abs(price_down))),
    }


def simulate_selected_strategy(
    event: dict[str, Any],
    candles: list[dict[str, Any]],
    variant: dict[str, Any],
    strategy_rank_source: str,
) -> dict[str, Any]:
    direction = event["direction"]
    if variant["strategy_id"] == HOLD8_ID:
        entry_offset_bars = 0
        trade = simulate_hold(candles[: AGG_HOURS * MINUTES_PER_HOUR], direction)
        trade["exit_reason"] = str(trade.get("exit_reason", "")).replace("HOLD_12H", "HOLD_8H")
        simulation_window_hours = AGG_HOURS
    else:
        entry_offset_bars = minutes_to_bars(variant.get("entry_delay_minutes", 0))
        trade = simulate_variant(event, candles, variant, "1m")
        simulation_window_hours = 12

    entry_price = float(trade["entry_price"])
    stats = path_stats(candles, entry_offset_bars, entry_price, direction)
    hourly = build_hourly_path(candles, entry_offset_bars, entry_price, direction)
    pnl = float(trade["pnl_pct"])
    hold8_pnl = numeric(stats["pnl_if_hold_8h_pct"])
    mfe = numeric(stats["directional_mfe_8h_pct"])
    abs_max = numeric(stats["abs_max_8h_pct"])
    exit_after_minutes = (int(trade["exit_time_ms"]) - int(trade["entry_time_ms"])) / 60_000

    if pnl > 0:
        result = "SUCCESS"
        success_binary: int | str = 1
    elif pnl < 0:
        result = "FAIL"
        success_binary = 0
    else:
        result = "FLAT"
        success_binary = ""

    row = {
        "strategy_id": variant["strategy_id"],
        "strategy_rank_source": strategy_rank_source,
        "rebuilt_rank": event.get("rebuilt_rank", event.get("rank", "")),
        "rank": event.get("rank", ""),
        "event_time_utc": event.get("event_time_utc", ""),
        "news_time_utc": event.get("news_time_utc", ""),
        "source_quality": event.get("source_quality", ""),
        "event_type": event.get("event_type", ""),
        "direction": direction,
        "entry_delay_minutes": int(variant.get("entry_delay_minutes", 0)),
        "simulation_window_hours": simulation_window_hours,
        "entry_time_utc": trade.get("entry_time_utc", ""),
        "exit_time_utc": trade.get("exit_time_utc", ""),
        "entry_time_ms": trade.get("entry_time_ms", ""),
        "exit_time_ms": trade.get("exit_time_ms", ""),
        "exit_reason": trade.get("exit_reason", ""),
        "result": result,
        "success_binary": success_binary,
        "pnl_pct": round_num(pnl),
        "pnl_if_hold_8h_pct": stats["pnl_if_hold_8h_pct"],
        "pnl_gap_vs_hold8_pct": round_num(pnl - hold8_pnl) if hold8_pnl is not None else "",
        "entry_price": round_num(entry_price, 2),
        "exit_price": round_num(trade.get("exit_price"), 2),
        "exit_after_minutes": round_num(exit_after_minutes, 3),
        "exit_in_hour": math.ceil(exit_after_minutes / 60.0) if exit_after_minutes > 0 else 0,
        "bars_used": trade.get("bars_used", ""),
        "hold_hours": round_num(trade.get("hold_hours")),
        "max_favorable_pct": round_num(trade.get("max_favorable_pct")),
        "max_adverse_pct": round_num(trade.get("max_adverse_pct")),
        "directional_mfe_8h_pct": stats["directional_mfe_8h_pct"],
        "directional_mae_8h_pct": stats["directional_mae_8h_pct"],
        "abs_max_8h_pct": stats["abs_max_8h_pct"],
        "capture_vs_directional_mfe_pct": round_num(pnl / mfe * 100) if mfe and mfe > 0 else "",
        "capture_vs_abs_max_pct": round_num(pnl / abs_max * 100) if abs_max and abs_max > 0 else "",
        "dataset_move_pct": event.get("move_pct", ""),
        "dataset_max_abs_change_horizon_pct": event.get("max_abs_change_horizon_pct", ""),
        "dataset_impact_peak_change_pct": event.get("impact_peak_change_pct", ""),
        "event": event.get("event", ""),
        "source": event.get("source", ""),
        "source_url": event.get("source_url", ""),
        "sl_pct": pct_or_blank(variant.get("sl_pct")),
        "trailing_pct": pct_or_blank(variant.get("trailing_pct")),
        "breakeven_trigger_pct": pct_or_blank(variant.get("breakeven_trigger_pct")),
        "stop_warmup_minutes": int(variant.get("stop_warmup_minutes", 0)),
        "note": variant.get("note", ""),
    }
    row.update(hourly)
    return row


def summarize_strategy(rows: list[dict[str, Any]], variant: dict[str, Any]) -> dict[str, Any]:
    pnls = [float(row["pnl_pct"]) for row in rows]
    positives = [pnl for pnl in pnls if pnl > 0]
    negatives = [pnl for pnl in pnls if pnl < 0]
    balanced = add_balances([{**row, "rank": row.get("rebuilt_rank", "")} for row in rows])
    counts = Counter(row["exit_reason"] for row in rows)
    gross_profit = sum(positives)
    gross_loss = abs(sum(negatives))
    event_times = [pd.to_datetime(row["news_time_utc"], errors="coerce", utc=True) for row in rows]
    event_times = [time for time in event_times if pd.notna(time)]

    peak_balance = START_BALANCE
    max_drawdown = 0.0
    for row in balanced:
        balance = float(row["balance_after"])
        peak_balance = max(peak_balance, balance)
        max_drawdown = min(max_drawdown, (balance / peak_balance - 1.0) * 100.0)

    def avg(column: str) -> float:
        values = [numeric(row.get(column)) for row in rows]
        values = [value for value in values if value is not None]
        return statistics.mean(values) if values else 0.0

    def total(column: str) -> float:
        values = [numeric(row.get(column)) for row in rows]
        return sum(value for value in values if value is not None)

    sum_directional_mfe = total("directional_mfe_8h_pct")
    sum_abs_max = total("abs_max_8h_pct")
    sum_hold8 = total("pnl_if_hold_8h_pct")

    return {
        "strategy_id": variant["strategy_id"],
        "hypothesis_group": variant["hypothesis_group"],
        "events_used": len(rows),
        "chronological_start_utc": event_times[0].strftime("%Y-%m-%dT%H:%M:%SZ") if event_times else "",
        "chronological_end_utc": event_times[-1].strftime("%Y-%m-%dT%H:%M:%SZ") if event_times else "",
        "winrate_pct": len(positives) / len(rows) * 100 if rows else 0.0,
        "pl_sum_pct": sum(pnls),
        "pl_avg_pct": statistics.mean(pnls) if pnls else 0.0,
        "pl_median_pct": statistics.median(pnls) if pnls else 0.0,
        "gross_profit_pct": gross_profit,
        "gross_loss_pct": gross_loss,
        "profit_factor": gross_profit / gross_loss if gross_loss else "",
        "final_balance": float(balanced[-1]["balance_after"]) if balanced else START_BALANCE,
        "portfolio_return_pct": (float(balanced[-1]["balance_after"]) / START_BALANCE - 1.0) * 100.0 if balanced else 0.0,
        "max_drawdown_pct": max_drawdown,
        "avg_dataset_move_pct": avg("dataset_move_pct"),
        "avg_dataset_max_abs_change_horizon_pct": avg("dataset_max_abs_change_horizon_pct"),
        "avg_abs_max_8h_pct_from_1m": avg("abs_max_8h_pct"),
        "avg_directional_mfe_8h_pct": avg("directional_mfe_8h_pct"),
        "avg_pnl_if_hold_8h_pct": avg("pnl_if_hold_8h_pct"),
        "sum_directional_mfe_8h_pct": sum_directional_mfe,
        "sum_abs_max_8h_pct": sum_abs_max,
        "sum_pnl_if_hold_8h_pct": sum_hold8,
        "total_capture_vs_directional_mfe_pct": sum(pnls) / sum_directional_mfe * 100 if sum_directional_mfe else "",
        "total_capture_vs_abs_max_pct": sum(pnls) / sum_abs_max * 100 if sum_abs_max else "",
        "hold8_total_capture_vs_directional_mfe_pct": sum_hold8 / sum_directional_mfe * 100 if sum_directional_mfe else "",
        "avg_capture_vs_directional_mfe_pct": avg("capture_vs_directional_mfe_pct"),
        "avg_exit_after_minutes": avg("exit_after_minutes"),
        "median_exit_after_minutes": statistics.median([numeric(row.get("exit_after_minutes")) or 0.0 for row in rows]) if rows else 0.0,
        "sl_exits": counts.get("SL", 0),
        "trailing_tp_exits": counts.get("TRAILING_TP", 0),
        "breakeven_exits": counts.get("BREAKEVEN_SL", 0),
        "timeout_or_hold_exits": sum(
            value for reason, value in counts.items() if str(reason).startswith("TIMEOUT") or str(reason).startswith("HOLD")
        ),
        "source_quality_counts": "; ".join(f"{key}:{value}" for key, value in Counter(row["source_quality"] for row in rows).most_common()),
        "note": variant.get("note", ""),
    }


SUMMARY_COLUMNS = [
    "strategy_id",
    "hypothesis_group",
    "events_used",
    "chronological_start_utc",
    "chronological_end_utc",
    "winrate_pct",
    "pl_sum_pct",
    "pl_avg_pct",
    "pl_median_pct",
    "gross_profit_pct",
    "gross_loss_pct",
    "profit_factor",
    "final_balance",
    "portfolio_return_pct",
    "max_drawdown_pct",
    "avg_dataset_move_pct",
    "avg_dataset_max_abs_change_horizon_pct",
    "avg_abs_max_8h_pct_from_1m",
    "avg_directional_mfe_8h_pct",
    "avg_pnl_if_hold_8h_pct",
    "sum_directional_mfe_8h_pct",
    "sum_abs_max_8h_pct",
    "sum_pnl_if_hold_8h_pct",
    "total_capture_vs_directional_mfe_pct",
    "total_capture_vs_abs_max_pct",
    "hold8_total_capture_vs_directional_mfe_pct",
    "avg_capture_vs_directional_mfe_pct",
    "avg_exit_after_minutes",
    "median_exit_after_minutes",
    "sl_exits",
    "trailing_tp_exits",
    "breakeven_exits",
    "timeout_or_hold_exits",
    "source_quality_counts",
    "note",
]


def write_sheet(workbook: xlsxwriter.Workbook, name: str, rows: list[dict[str, Any]], columns: list[str]) -> None:
    worksheet = workbook.add_worksheet(name[:31])
    header_fmt = workbook.add_format({"bold": True, "bg_color": "#D9EAF7", "border": 1})
    wrap_fmt = workbook.add_format({"text_wrap": True, "valign": "top"})
    pct_fmt = workbook.add_format({"num_format": "0.000"})
    price_fmt = workbook.add_format({"num_format": "0.00"})
    url_fmt = workbook.add_format({"font_color": "blue", "underline": 1})
    for col_idx, column in enumerate(columns):
        worksheet.write(0, col_idx, column, header_fmt)
    for row_idx, row in enumerate(rows, start=1):
        for col_idx, column in enumerate(columns):
            value = row.get(column, "")
            if value is None or (isinstance(value, float) and math.isnan(value)):
                value = ""
            if column == "source_url" and str(value).startswith("http"):
                worksheet.write_url(row_idx, col_idx, str(value), url_fmt, string=str(value)[:255])
            elif isinstance(value, bool):
                worksheet.write_number(row_idx, col_idx, int(value), pct_fmt)
            elif isinstance(value, (int, float)) and value != "":
                fmt = price_fmt if column.endswith("_price") or column in {"entry_price", "exit_price", "final_balance"} else pct_fmt
                worksheet.write_number(row_idx, col_idx, float(value), fmt)
            else:
                fmt = wrap_fmt if column in {"event", "source_url", "note", "source_quality_counts"} else None
                worksheet.write(row_idx, col_idx, value, fmt)
    worksheet.freeze_panes(1, 0)
    if rows:
        worksheet.autofilter(0, 0, len(rows), len(columns) - 1)
    for col_idx, column in enumerate(columns):
        width = 13
        if column in {"event", "source_url", "note", "source_quality_counts"}:
            width = 55
        elif column.endswith("_utc"):
            width = 21
        elif column in {"strategy_id"}:
            width = 38
        elif column in {"source_quality", "event_type", "exit_reason"}:
            width = 28
        worksheet.set_column(col_idx, col_idx, width)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--events-input", type=Path, default=INPUT_EVENTS)
    parser.add_argument("--simulation-input", type=Path, default=INPUT_SIMULATION)
    parser.add_argument("--output", type=Path, default=OUTPUT_WORKBOOK)
    parser.add_argument("--symbol", default="BTCUSDT")
    parser.add_argument("--sleep", type=float, default=0.0)
    parser.add_argument("--source-quality", nargs="*")
    parser.add_argument("--dedupe-source-news", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    top_ids, selection = select_top_strategy_ids(args.simulation_input)
    variants = get_variants(top_ids)
    events, input_skipped = read_linked_events(args.events_input, "all_events_with_trump")
    events, quality_skipped = filter_source_quality(events, args.source_quality)
    input_skipped.extend(quality_skipped)
    if args.dedupe_source_news:
        events, duplicate_skipped = dedupe_by_source_news(events)
        input_skipped.extend(duplicate_skipped)
    cache_path = runtime_file("linked_source_events_trade_candle_cache_1m_2026-06-12.json")
    candles_by_rank, candle_skipped, diagnostics = build_candle_map(
        events,
        "1m",
        args.symbol,
        12.0,
        args.sleep,
        cache_path,
    )
    usable_events = [event for event in events if str(event["rank"]) in candles_by_rank]

    strategy_rows: dict[str, list[dict[str, Any]]] = {}
    summary_rows: list[dict[str, Any]] = []
    for idx, variant in enumerate(variants, start=1):
        rank_source = str(idx) if variant["strategy_id"] != HOLD8_ID else "manual_hold8"
        rows = [
            simulate_selected_strategy(
                event,
                candles_by_rank[str(event["rank"])],
                variant,
                rank_source,
            )
            for event in usable_events
        ]
        rows = sorted(rows, key=lambda row: (row["news_time_utc"], float(row["rebuilt_rank"])))
        strategy_rows[variant["strategy_id"]] = rows
        summary_rows.append(summarize_strategy(rows, variant))

    selection_rows = selection.to_dict("records")
    selection_rows.append(
        {
            "selection_rank": "manual_hold8",
            "strategy_id": HOLD8_ID,
            "timeframe": "1m",
            "sample_type": "diagnostic_control",
            "pl_sum_pct": "",
            "note": "Added by request: 8h hold without stop.",
        }
    )
    methodology = [
        {"metric": "events_input", "value": str(args.events_input)},
        {"metric": "simulation_input_for_top3", "value": str(args.simulation_input)},
        {"metric": "top3_selection_rule", "value": "1m independent_all_trades, sorted by pl_sum_pct, excluding control and diagnostic strategies"},
        {"metric": "extra_strategy", "value": HOLD8_ID},
        {"metric": "minute_candle_cache", "value": str(cache_path)},
        {"metric": "events_with_source_url_before_candle_filter", "value": len(events)},
        {"metric": "events_used", "value": len(usable_events)},
        {"metric": "hourly_aggregation", "value": "1m candles are aggregated into h01-h08 columns from each strategy entry time"},
        {"metric": "top3_strategy_window", "value": "Original strategy simulation uses the same 12h max window as the prior simulation file"},
        {"metric": "hold8_window", "value": "The manual control holds exactly the first 8h after entry with no stop"},
    ]

    workbook = xlsxwriter.Workbook(str(args.output))
    write_sheet(workbook, "strategy_summary", summary_rows, SUMMARY_COLUMNS)
    write_sheet(workbook, "top3_selection", selection_rows, sorted({key for row in selection_rows for key in row}))
    columns = BASE_COLUMNS + ["sl_pct", "trailing_pct", "breakeven_trigger_pct", "stop_warmup_minutes", "success_binary"] + hourly_columns()
    for idx, variant in enumerate(variants, start=1):
        write_sheet(workbook, clean_sheet_name(variant["strategy_id"], idx), strategy_rows[variant["strategy_id"]], columns)
    skipped_rows = input_skipped + candle_skipped
    write_sheet(workbook, "skipped_events", skipped_rows, sorted({key for row in skipped_rows for key in row}) if skipped_rows else ["reason"])
    write_sheet(workbook, "candle_diagnostics", [diagnostics], sorted(diagnostics))
    write_sheet(workbook, "methodology", methodology, ["metric", "value"])
    workbook.close()

    print(args.output)
    print(pd.DataFrame(summary_rows)[
        [
            "strategy_id",
            "events_used",
            "winrate_pct",
            "pl_sum_pct",
            "pl_avg_pct",
            "avg_dataset_max_abs_change_horizon_pct",
            "avg_abs_max_8h_pct_from_1m",
            "avg_directional_mfe_8h_pct",
            "avg_pnl_if_hold_8h_pct",
            "avg_capture_vs_directional_mfe_pct",
        ]
    ].to_string(index=False))


if __name__ == "__main__":
    main()
