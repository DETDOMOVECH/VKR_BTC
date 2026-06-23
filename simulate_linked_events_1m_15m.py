"""Simulate linked-source rebuilt events on 1m and 15m BTC candles."""

from __future__ import annotations

import argparse
import json
import math
import statistics
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import xlsxwriter

from btc_news_event_12h_backtest import (
    INTERVAL_MS,
    START_BALANCE,
    add_balances,
    candle_to_dict,
    ceil_to_interval_ms,
    fetch_klines,
    iso_ms,
    parse_utc,
    select_non_overlapping,
)
from btc_news_event_risk_experiment import simulate_variant, strategy_variants
from project_paths import runtime_file


INPUT_WORKBOOK = runtime_file(
    "btc_events_rebuilt_impact_h8_abs4_with_trump_truthsocial_features_2026-06-12.xlsx"
)
OUTPUT_WORKBOOK = runtime_file("linked_source_events_trading_simulation_1m_15m_2026-06-12.xlsx")

SUMMARY_COLUMNS = [
    "timeframe",
    "rank_by_timeframe_portfolio_return",
    "strategy_id",
    "hypothesis_group",
    "sample_type",
    "events_used",
    "chronological_start_utc",
    "chronological_end_utc",
    "winrate_pct",
    "nonnegative_rate_pct",
    "positive_trades",
    "negative_trades",
    "flat_trades",
    "pl_sum_pct",
    "pl_avg_pct",
    "pl_median_pct",
    "gross_profit_pct",
    "gross_loss_pct",
    "profit_factor",
    "final_balance",
    "portfolio_return_pct",
    "max_drawdown_pct",
    "avg_win_pct",
    "avg_loss_pct",
    "avg_hold_hours",
    "median_hold_hours",
    "avg_max_favorable_pct",
    "avg_max_adverse_pct",
    "sl_exits",
    "trailing_tp_exits",
    "breakeven_exits",
    "timeout_or_hold_exits",
    "bars1_exits",
    "bars2_exits",
    "long_trades",
    "short_trades",
    "source_quality_counts",
    "event_type_counts",
    "sl_pct",
    "trailing_pct",
    "breakeven_trigger_pct",
    "entry_delay_minutes",
    "stop_warmup_minutes",
    "note",
]

TRADE_COLUMNS = [
    "timeframe",
    "strategy_id",
    "hypothesis_group",
    "portfolio_selected",
    "result",
    "success_binary",
    "pnl_pct",
    "exit_reason",
    "direction",
    "rank",
    "rebuilt_rank",
    "event_time_utc",
    "news_time_utc",
    "entry_time_utc",
    "exit_time_utc",
    "hold_hours",
    "entry_price",
    "exit_price",
    "max_favorable_pct",
    "max_adverse_pct",
    "event_type",
    "source_quality",
    "source",
    "source_url",
    "move_pct",
    "max_abs_change_horizon_pct",
    "impact_peak_change_pct",
    "sl_pct",
    "trailing_pct",
    "breakeven_trigger_pct",
    "entry_delay_minutes",
    "stop_warmup_minutes",
    "event",
    "note",
]

EVENT_COLUMNS = [
    "rank",
    "rebuilt_rank",
    "event_time_utc",
    "news_time_utc",
    "direction",
    "signal",
    "event_type",
    "source_quality",
    "source",
    "source_url",
    "move_pct",
    "max_abs_change_horizon_pct",
    "impact_peak_change_pct",
    "event",
]


def normalize_text(value: Any) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return ""
    return str(value).strip()


def pct_or_blank(value: float | None) -> float | str:
    return "" if value is None else value * 100


def normalize_direction(value: Any) -> str:
    signal = normalize_text(value).upper()
    if signal in {"BULL", "BULLISH", "LONG"}:
        return "LONG"
    if signal in {"BEAR", "BEARISH", "SHORT"}:
        return "SHORT"
    return ""


def read_linked_events(path: Path, sheet_name: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    df = pd.read_excel(path, sheet_name=sheet_name)
    events: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for row_idx, row in df.iterrows():
        source_url = normalize_text(row.get("source_url"))
        rebuilt_rank = normalize_text(row.get("rebuilt_rank")) or normalize_text(row.get("rank"))
        event_text = normalize_text(row.get("event"))
        if not source_url or source_url.upper() == "UNKNOWN":
            continue
        if not event_text or event_text.upper() == "UNKNOWN":
            skipped.append(
                {
                    "row_number": int(row_idx) + 2,
                    "rebuilt_rank": rebuilt_rank,
                    "reason": "missing_event_text",
                    "source_url": source_url,
                }
            )
            continue

        news_dt = parse_utc(row.get("news_time_utc")) or parse_utc(row.get("event_time_utc"))
        event_dt = parse_utc(row.get("event_time_utc"))
        if news_dt is None:
            skipped.append(
                {
                    "row_number": int(row_idx) + 2,
                    "rebuilt_rank": rebuilt_rank,
                    "reason": "missing_or_bad_news_time_utc",
                    "source_url": source_url,
                }
            )
            continue

        direction = normalize_direction(row.get("signal"))
        if not direction:
            skipped.append(
                {
                    "row_number": int(row_idx) + 2,
                    "rebuilt_rank": rebuilt_rank,
                    "reason": "missing_or_bad_signal",
                    "source_url": source_url,
                    "signal": row.get("signal", ""),
                }
            )
            continue

        news_delay = ""
        if event_dt is not None:
            news_delay = round((news_dt - event_dt).total_seconds() / 60.0, 3)

        rank = rebuilt_rank or str(len(events) + 1)
        events.append(
            {
                "rank": rank,
                "rebuilt_rank": rank,
                "event_time_utc": iso_dt(event_dt),
                "news_time_utc": iso_dt(news_dt),
                "news_delay_minutes": news_delay,
                "signal": normalize_text(row.get("signal")).upper(),
                "direction": direction,
                "event_type": normalize_text(row.get("event_type")),
                "event": event_text,
                "source": normalize_text(row.get("source")),
                "source_type": normalize_text(row.get("source_type")),
                "source_url": source_url,
                "source_quality": normalize_text(row.get("source_quality")),
                "dataset_link_status": normalize_text(row.get("dataset_link_status")),
                "move_pct": row.get("move_pct", ""),
                "max_abs_change_horizon_pct": row.get("max_abs_change_horizon_pct", ""),
                "impact_peak_change_pct": row.get("impact_peak_change_pct", ""),
                "original_entry_price": row.get("entry_price", ""),
                "_news_dt": news_dt,
                "_event_dt": event_dt,
            }
        )

    events.sort(key=lambda item: (item["_news_dt"], numeric_rank(item.get("rank"))))
    return events, skipped


def filter_source_quality(
    events: list[dict[str, Any]],
    allowed_qualities: list[str] | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not allowed_qualities:
        return events, []
    allowed = {quality.strip() for quality in allowed_qualities if quality.strip()}
    kept: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for event in events:
        if event.get("source_quality", "") in allowed:
            kept.append(event)
        else:
            skipped.append(
                {
                    "rebuilt_rank": event.get("rebuilt_rank", ""),
                    "news_time_utc": event.get("news_time_utc", ""),
                    "source_quality": event.get("source_quality", ""),
                    "source_url": event.get("source_url", ""),
                    "reason": "source_quality_filter",
                }
            )
    return kept, skipped


def dedupe_by_source_news(events: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    best_by_pair: dict[tuple[str, str], dict[str, Any]] = {}
    skipped: list[dict[str, Any]] = []

    def score(event: dict[str, Any]) -> tuple[float, float]:
        delay = numeric_rank(event.get("news_delay_minutes"))
        if delay == 10**9:
            delay_score = 10**9
        else:
            delay_score = abs(delay)
        return delay_score, numeric_rank(event.get("rank"))

    for event in events:
        key = (str(event.get("source_url", "")).strip().lower(), str(event.get("news_time_utc", "")).strip())
        current = best_by_pair.get(key)
        if current is None:
            best_by_pair[key] = event
            continue
        if score(event) < score(current):
            skipped.append(
                {
                    "rebuilt_rank": current.get("rebuilt_rank", ""),
                    "news_time_utc": current.get("news_time_utc", ""),
                    "source_quality": current.get("source_quality", ""),
                    "source_url": current.get("source_url", ""),
                    "reason": "duplicate_source_url_news_time_dropped",
                    "kept_rebuilt_rank": event.get("rebuilt_rank", ""),
                }
            )
            best_by_pair[key] = event
        else:
            skipped.append(
                {
                    "rebuilt_rank": event.get("rebuilt_rank", ""),
                    "news_time_utc": event.get("news_time_utc", ""),
                    "source_quality": event.get("source_quality", ""),
                    "source_url": event.get("source_url", ""),
                    "reason": "duplicate_source_url_news_time_dropped",
                    "kept_rebuilt_rank": current.get("rebuilt_rank", ""),
                }
            )

    deduped = sorted(best_by_pair.values(), key=lambda item: (item["_news_dt"], numeric_rank(item.get("rank"))))
    return deduped, skipped


def iso_dt(dt: datetime | None) -> str:
    if dt is None:
        return ""
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def numeric_rank(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 10**9


def cache_key(symbol: str, interval: str, start_ms: int, end_ms: int) -> str:
    return f"{symbol}:{interval}:{start_ms}:{end_ms}"


def expected_bars(interval: str, timeout_hours: float) -> int:
    return int(round(timeout_hours * 60 * 60 * 1000 / INTERVAL_MS[interval]))


def event_window(event: dict[str, Any], interval: str, timeout_hours: float) -> tuple[int, int]:
    start_ms = ceil_to_interval_ms(event["_news_dt"], INTERVAL_MS[interval])
    end_ms = start_ms + int(timeout_hours * 60 * 60 * 1000)
    return start_ms, end_ms


def complete_window(candles: list[dict[str, Any]], start_ms: int, interval: str, timeout_hours: float) -> list[dict[str, Any]]:
    expected = expected_bars(interval, timeout_hours)
    by_open = {int(candle["open_time"]): candle for candle in candles}
    wanted = [start_ms + idx * INTERVAL_MS[interval] for idx in range(expected)]
    if not all(open_time in by_open for open_time in wanted):
        return []
    return [by_open[open_time] for open_time in wanted]


def load_cache(path: Path) -> dict[str, list[dict[str, Any]]]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def save_cache(path: Path, cache: dict[str, list[dict[str, Any]]]) -> None:
    path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")


def build_candle_map(
    events: list[dict[str, Any]],
    interval: str,
    symbol: str,
    timeout_hours: float,
    sleep_seconds: float,
    cache_path: Path,
) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]], dict[str, Any]]:
    cache = load_cache(cache_path)
    candles_by_rank: dict[str, list[dict[str, Any]]] = {}
    skipped: list[dict[str, Any]] = []
    requests_used = 0
    cache_hits = 0
    cache_misses = 0
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)

    for event in events:
        start_ms, end_ms = event_window(event, interval, timeout_hours)
        key = cache_key(symbol, interval, start_ms, end_ms)
        raw_candles = cache.get(key)
        if raw_candles is None:
            fetched, requests = fetch_klines(symbol, interval, start_ms, min(end_ms, now_ms), sleep_seconds)
            raw_candles = [candle_to_dict(item) for item in fetched]
            cache[key] = raw_candles
            requests_used += requests
            cache_misses += 1
        else:
            cache_hits += 1

        complete = complete_window(raw_candles, start_ms, interval, timeout_hours)
        if not complete:
            skipped.append(
                {
                    "timeframe": interval,
                    "rebuilt_rank": event.get("rebuilt_rank", ""),
                    "news_time_utc": event.get("news_time_utc", ""),
                    "event_time_utc": event.get("event_time_utc", ""),
                    "source_quality": event.get("source_quality", ""),
                    "source_url": event.get("source_url", ""),
                    "reason": "missing_or_incomplete_12h_candle_window",
                    "entry_time_utc": iso_ms(start_ms),
                    "required_end_utc": iso_ms(end_ms),
                    "available_candles": len(raw_candles),
                    "expected_candles": expected_bars(interval, timeout_hours),
                }
            )
            continue
        candles_by_rank[str(event["rank"])] = complete

    save_cache(cache_path, cache)
    diagnostics = {
        "timeframe": interval,
        "cache_path": str(cache_path),
        "cache_hits": cache_hits,
        "cache_misses": cache_misses,
        "binance_requests": requests_used,
        "events_with_complete_candles": len(candles_by_rank),
        "events_skipped_incomplete_candles": len(skipped),
    }
    return candles_by_rank, skipped, diagnostics


def result_fields(pnl_pct: float) -> dict[str, Any]:
    if pnl_pct > 0:
        return {"result": "SUCCESS", "success_binary": 1}
    if pnl_pct < 0:
        return {"result": "FAIL", "success_binary": 0}
    return {"result": "FLAT", "success_binary": ""}


def add_timeframe_to_trade(row: dict[str, Any], timeframe: str, portfolio_selected: bool) -> dict[str, Any]:
    out = dict(row)
    out["timeframe"] = timeframe
    out["portfolio_selected"] = int(portfolio_selected)
    out.update(result_fields(float(out["pnl_pct"])))
    return out


def source_counts(rows: list[dict[str, Any]], column: str) -> str:
    counts = Counter(normalize_text(row.get(column)) or "UNKNOWN" for row in rows)
    return "; ".join(f"{key}:{value}" for key, value in counts.most_common())


def summarize_strategy(
    rows: list[dict[str, Any]],
    variant: dict[str, Any],
    timeframe: str,
    sample_type: str,
) -> dict[str, Any]:
    total = len(rows)
    pnls = [float(row["pnl_pct"]) for row in rows]
    positives = [pnl for pnl in pnls if pnl > 0]
    negatives = [pnl for pnl in pnls if pnl < 0]
    counts = Counter(row["exit_reason"] for row in rows)
    balance_peak = START_BALANCE
    max_drawdown = 0.0
    for row in rows:
        balance = float(row["balance_after"])
        balance_peak = max(balance_peak, balance)
        if balance_peak:
            max_drawdown = min(max_drawdown, (balance / balance_peak - 1.0) * 100)

    gross_profit = sum(positives)
    gross_loss = abs(sum(negatives))
    event_times = [parse_utc(row.get("news_time_utc")) for row in rows]
    event_times = [dt for dt in event_times if dt is not None]

    return {
        "timeframe": timeframe,
        "rank_by_timeframe_portfolio_return": "",
        "strategy_id": variant["strategy_id"],
        "hypothesis_group": variant["hypothesis_group"],
        "sample_type": sample_type,
        "events_used": total,
        "chronological_start_utc": iso_dt(min(event_times)) if event_times else "",
        "chronological_end_utc": iso_dt(max(event_times)) if event_times else "",
        "winrate_pct": len(positives) / total * 100 if total else 0.0,
        "nonnegative_rate_pct": (total - len(negatives)) / total * 100 if total else 0.0,
        "positive_trades": len(positives),
        "negative_trades": len(negatives),
        "flat_trades": sum(1 for pnl in pnls if abs(pnl) < 1e-12),
        "pl_sum_pct": sum(pnls),
        "pl_avg_pct": statistics.mean(pnls) if pnls else 0.0,
        "pl_median_pct": statistics.median(pnls) if pnls else 0.0,
        "gross_profit_pct": gross_profit,
        "gross_loss_pct": gross_loss,
        "profit_factor": gross_profit / gross_loss if gross_loss else "",
        "final_balance": float(rows[-1]["balance_after"]) if rows else START_BALANCE,
        "portfolio_return_pct": (float(rows[-1]["balance_after"]) / START_BALANCE - 1) * 100 if rows else 0.0,
        "max_drawdown_pct": max_drawdown,
        "avg_win_pct": statistics.mean(positives) if positives else 0.0,
        "avg_loss_pct": statistics.mean(negatives) if negatives else 0.0,
        "avg_hold_hours": statistics.mean(float(row["hold_hours"]) for row in rows) if rows else 0.0,
        "median_hold_hours": statistics.median(float(row["hold_hours"]) for row in rows) if rows else 0.0,
        "avg_max_favorable_pct": statistics.mean(float(row["max_favorable_pct"]) for row in rows) if rows else 0.0,
        "avg_max_adverse_pct": statistics.mean(float(row["max_adverse_pct"]) for row in rows) if rows else 0.0,
        "sl_exits": counts.get("SL", 0),
        "trailing_tp_exits": counts.get("TRAILING_TP", 0),
        "breakeven_exits": counts.get("BREAKEVEN_SL", 0),
        "timeout_or_hold_exits": sum(
            value for reason, value in counts.items() if reason.startswith("TIMEOUT") or reason.startswith("HOLD")
        ),
        "bars1_exits": sum(1 for row in rows if int(row["bars_used"]) == 1),
        "bars2_exits": sum(1 for row in rows if int(row["bars_used"]) <= 2),
        "long_trades": sum(1 for row in rows if row.get("direction") == "LONG"),
        "short_trades": sum(1 for row in rows if row.get("direction") == "SHORT"),
        "source_quality_counts": source_counts(rows, "source_quality"),
        "event_type_counts": source_counts(rows, "event_type"),
        "sl_pct": pct_or_blank(variant.get("sl_pct")),
        "trailing_pct": pct_or_blank(variant.get("trailing_pct")),
        "breakeven_trigger_pct": pct_or_blank(variant.get("breakeven_trigger_pct")),
        "entry_delay_minutes": int(variant.get("entry_delay_minutes", 0)),
        "stop_warmup_minutes": int(variant.get("stop_warmup_minutes", 0)),
        "note": variant.get("note", ""),
    }


def simulate_timeframe(
    events: list[dict[str, Any]],
    candles_by_rank: dict[str, list[dict[str, Any]]],
    variants: list[dict[str, Any]],
    timeframe: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    summary_rows: list[dict[str, Any]] = []
    independent_trade_rows: list[dict[str, Any]] = []
    portfolio_trade_rows: list[dict[str, Any]] = []
    events_with_candles = [event for event in events if str(event["rank"]) in candles_by_rank]

    for variant in variants:
        raw_rows = [
            simulate_variant(event, candles_by_rank[str(event["rank"])], variant, timeframe)
            for event in events_with_candles
        ]
        selected_rows = select_non_overlapping(raw_rows)
        selected_keys = {
            (str(row["rank"]), row["entry_time_utc"], row["strategy_id"])
            for row in selected_rows
        }
        independent = add_balances(raw_rows)
        portfolio = add_balances(selected_rows)

        independent_with_flags = [
            add_timeframe_to_trade(
                row,
                timeframe,
                (str(row["rank"]), row["entry_time_utc"], row["strategy_id"]) in selected_keys,
            )
            for row in independent
        ]
        portfolio_with_flags = [add_timeframe_to_trade(row, timeframe, True) for row in portfolio]

        summary_rows.append(summarize_strategy(independent_with_flags, variant, timeframe, "independent_all_trades"))
        summary_rows.append(summarize_strategy(portfolio_with_flags, variant, timeframe, "single_position_portfolio"))
        independent_trade_rows.extend(independent_with_flags)
        portfolio_trade_rows.extend(portfolio_with_flags)

    portfolio_summaries = [row for row in summary_rows if row["sample_type"] == "single_position_portfolio"]
    ranked = sorted(
        portfolio_summaries,
        key=lambda row: (float(row["portfolio_return_pct"]), float(row["profit_factor"] or 0)),
        reverse=True,
    )
    rank_map = {(row["timeframe"], row["strategy_id"]): idx for idx, row in enumerate(ranked, start=1)}
    for row in summary_rows:
        if row["sample_type"] == "single_position_portfolio":
            row["rank_by_timeframe_portfolio_return"] = rank_map[(row["timeframe"], row["strategy_id"])]

    return summary_rows, independent_trade_rows, portfolio_trade_rows


def compact_rows(rows: list[dict[str, Any]], columns: list[str]) -> list[dict[str, Any]]:
    return [{column: row.get(column, "") for column in columns} for row in rows]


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
            if value is None or (isinstance(value, float) and math.isnan(value)):
                value = ""
            if column == "source_url" and str(value).startswith("http"):
                worksheet.write_url(row_idx, col_idx, str(value), url_fmt, string=str(value)[:255])
            elif isinstance(value, bool):
                worksheet.write_number(row_idx, col_idx, int(value), num_fmt)
            elif isinstance(value, (int, float)) and value != "":
                fmt = price_fmt if column in {"entry_price", "exit_price", "final_balance"} else num_fmt
                worksheet.write_number(row_idx, col_idx, float(value), fmt)
            else:
                fmt = wrap_fmt if column in {"event", "source_url", "note", "source_quality_counts", "event_type_counts"} else None
                worksheet.write(row_idx, col_idx, value, fmt)

    worksheet.freeze_panes(1, 0)
    if rows:
        worksheet.autofilter(0, 0, len(rows), max(0, len(columns) - 1))
    for col_idx, column in enumerate(columns):
        width = 14
        if column in {"event", "source_url", "note", "source_quality_counts", "event_type_counts"}:
            width = 56
        elif column.endswith("_utc"):
            width = 21
        elif column in {"strategy_id"}:
            width = 38
        elif column in {"hypothesis_group", "exit_reason", "event_type", "source_quality"}:
            width = 28
        worksheet.set_column(col_idx, col_idx, width)


def write_workbook(
    output: Path,
    summary_rows: list[dict[str, Any]],
    trades_by_timeframe: dict[str, list[dict[str, Any]]],
    portfolio_by_timeframe: dict[str, list[dict[str, Any]]],
    events: list[dict[str, Any]],
    used_by_timeframe: dict[str, set[str]],
    skipped_rows: list[dict[str, Any]],
    diagnostics: list[dict[str, Any]],
    variants_count: int,
    timeout_hours: float,
    input_path: Path,
) -> None:
    workbook = xlsxwriter.Workbook(str(output))
    write_sheet(
        workbook,
        "summary_by_strategy",
        sorted(
            summary_rows,
            key=lambda row: (
                row["timeframe"],
                row["sample_type"],
                row["rank_by_timeframe_portfolio_return"] or 999,
                row["strategy_id"],
            ),
        ),
        SUMMARY_COLUMNS,
    )
    for timeframe in ["1m", "15m"]:
        rows = [row for row in summary_rows if row["timeframe"] == timeframe and row["sample_type"] == "single_position_portfolio"]
        write_sheet(
            workbook,
            f"ranking_{timeframe}",
            sorted(rows, key=lambda row: row["rank_by_timeframe_portfolio_return"] or 999),
            SUMMARY_COLUMNS,
        )
        write_sheet(workbook, f"trades_{timeframe}", compact_rows(trades_by_timeframe[timeframe], TRADE_COLUMNS), TRADE_COLUMNS)
        write_sheet(
            workbook,
            f"portfolio_trades_{timeframe}",
            compact_rows(portfolio_by_timeframe[timeframe], TRADE_COLUMNS),
            TRADE_COLUMNS,
        )

    event_rows: list[dict[str, Any]] = []
    for event in events:
        row = {column: event.get(column, "") for column in EVENT_COLUMNS}
        row["used_1m"] = int(str(event["rank"]) in used_by_timeframe["1m"])
        row["used_15m"] = int(str(event["rank"]) in used_by_timeframe["15m"])
        event_rows.append(row)
    write_sheet(workbook, "events_with_source_url", event_rows, EVENT_COLUMNS + ["used_1m", "used_15m"])
    write_sheet(workbook, "skipped_events", skipped_rows, sorted({key for row in skipped_rows for key in row}) if skipped_rows else ["reason"])
    write_sheet(workbook, "candle_diagnostics", diagnostics, sorted({key for row in diagnostics for key in row}))

    methodology = [
        {"metric": "input_workbook", "value": str(input_path)},
        {"metric": "input_sheet", "value": "all_events_with_trump"},
        {"metric": "event_filter", "value": "source_url is non-empty and signal is BULLISH/SHORT"},
        {"metric": "linked_source_events_before_candles", "value": len(events)},
        {"metric": "strategy_variants", "value": variants_count},
        {"metric": "timeframes", "value": "1m; 15m"},
        {"metric": "timeout_hours", "value": timeout_hours},
        {"metric": "entry_anchor", "value": "news_time_utc rounded up to the next candle open; event_time_utc used only if news_time_utc is missing"},
        {"metric": "price_data", "value": "Binance public BTCUSDT klines fetched into local runtime_outputs cache"},
        {"metric": "incomplete_windows", "value": "events without a full 12h candle window are skipped"},
        {"metric": "signal_warning", "value": "signal is the dataset/oracle direction, not an independent live LLM prediction"},
        {"metric": "pl_sum_pct", "value": "sum of per-trade percent P/L in the sample"},
        {"metric": "portfolio_return_pct", "value": "compounded return from START_BALANCE=100 in chronological order"},
    ]
    write_sheet(workbook, "methodology", methodology, ["metric", "value"])
    workbook.close()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, default=INPUT_WORKBOOK)
    parser.add_argument("--sheet", default="all_events_with_trump")
    parser.add_argument("--output", type=Path, default=OUTPUT_WORKBOOK)
    parser.add_argument("--symbol", default="BTCUSDT")
    parser.add_argument("--timeout-hours", type=float, default=12.0)
    parser.add_argument("--sleep", type=float, default=0.05)
    parser.add_argument("--strategy-ids", nargs="*")
    parser.add_argument("--source-quality", nargs="*")
    parser.add_argument("--dedupe-source-news", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    events, skipped = read_linked_events(args.input, args.sheet)
    events, quality_skipped = filter_source_quality(events, args.source_quality)
    skipped.extend(quality_skipped)
    if args.dedupe_source_news:
        events, duplicate_skipped = dedupe_by_source_news(events)
        skipped.extend(duplicate_skipped)
    variants = strategy_variants()
    if args.strategy_ids:
        allowed = set(args.strategy_ids)
        variants = [variant for variant in variants if variant["strategy_id"] in allowed]
        missing = sorted(allowed - {variant["strategy_id"] for variant in variants})
        if missing:
            raise SystemExit(f"Unknown strategy_id(s): {', '.join(missing)}")

    all_summary: list[dict[str, Any]] = []
    trades_by_timeframe: dict[str, list[dict[str, Any]]] = {}
    portfolio_by_timeframe: dict[str, list[dict[str, Any]]] = {}
    used_by_timeframe: dict[str, set[str]] = {}
    diagnostics: list[dict[str, Any]] = []
    skipped_all = list(skipped)

    for timeframe in ["1m", "15m"]:
        cache_path = runtime_file(f"linked_source_events_trade_candle_cache_{timeframe}_2026-06-12.json")
        candles_by_rank, candle_skipped, diag = build_candle_map(
            events,
            timeframe,
            args.symbol,
            args.timeout_hours,
            args.sleep,
            cache_path,
        )
        skipped_all.extend(candle_skipped)
        diagnostics.append(diag)
        used_by_timeframe[timeframe] = set(candles_by_rank)
        summary, trades, portfolio = simulate_timeframe(events, candles_by_rank, variants, timeframe)
        all_summary.extend(summary)
        trades_by_timeframe[timeframe] = trades
        portfolio_by_timeframe[timeframe] = portfolio

    write_workbook(
        args.output,
        all_summary,
        trades_by_timeframe,
        portfolio_by_timeframe,
        events,
        used_by_timeframe,
        skipped_all,
        diagnostics,
        len(variants),
        args.timeout_hours,
        args.input,
    )

    compact_summary = [
        row
        for row in all_summary
        if row["sample_type"] == "single_position_portfolio"
        and row["rank_by_timeframe_portfolio_return"] in {1, 2, 3}
    ]
    print(args.output)
    print(pd.DataFrame(compact_summary)[
        [
            "timeframe",
            "rank_by_timeframe_portfolio_return",
            "strategy_id",
            "events_used",
            "winrate_pct",
            "pl_sum_pct",
            "portfolio_return_pct",
            "profit_factor",
            "chronological_start_utc",
            "chronological_end_utc",
        ]
    ].to_string(index=False))


if __name__ == "__main__":
    main()
