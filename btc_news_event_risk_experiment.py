"""Compare risk-management hypotheses for linked BTC news events.

The experiment uses the same 154 linked events and cached 15m BTCUSDT candles as
the compact 12h backtest. It keeps the signal as an oracle/proxy label and
compares strategy variants in long format.
"""

from __future__ import annotations

import argparse
import json
import statistics
from collections import Counter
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
)
from project_paths import runtime_file


GENERIC_SOURCE_URLS = {
    "https://www.bls.gov/",
    "https://www.bls.gov",
    "https://www.federalreserve.gov/",
    "https://www.federalreserve.gov",
    "http://www.bea.gov",
    "http://www.bea.gov/",
    "https://www.bea.gov",
    "https://www.bea.gov/",
    "https://www.sec.gov/",
    "https://www.sec.gov",
}


SUMMARY_COLUMNS = [
    "rank_by_portfolio_return",
    "strategy_id",
    "hypothesis_group",
    "sample_type",
    "sl_pct",
    "trailing_pct",
    "breakeven_trigger_pct",
    "entry_delay_minutes",
    "stop_warmup_minutes",
    "trades",
    "positive_trades",
    "negative_trades",
    "flat_trades",
    "positive_rate_pct",
    "nonnegative_rate_pct",
    "avg_pnl_pct",
    "median_pnl_pct",
    "sum_pnl_pct",
    "avg_win_pct",
    "avg_loss_pct",
    "payoff_ratio",
    "profit_factor",
    "final_balance",
    "total_return_pct",
    "max_drawdown_pct",
    "sl_exits",
    "trailing_tp_exits",
    "breakeven_exits",
    "timeout_or_hold_exits",
    "bars1_exits",
    "bars2_exits",
    "avg_hold_hours",
    "median_hold_hours",
    "avg_max_favorable_pct",
    "avg_max_adverse_pct",
    "note",
]

TRADE_COLUMNS = [
    "strategy_id",
    "hypothesis_group",
    "portfolio_selected",
    "result",
    "success_binary",
    "pnl_pct",
    "exit_reason",
    "direction",
    "rank",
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
    "sl_pct",
    "trailing_pct",
    "breakeven_trigger_pct",
    "entry_delay_minutes",
    "stop_warmup_minutes",
]

RECOVERY_COLUMNS = [
    "rank",
    "event",
    "direction",
    "news_time_utc",
    "entry_time_utc",
    "exit_time_utc",
    "pnl_pct",
    "future_max_favorable_after_exit_pct",
    "future_12h_close_pnl_pct",
    "future_reached_0p5pct",
    "future_reached_1p0pct",
    "future_reached_1p5pct",
    "event_type",
    "source",
    "source_url",
]


def iso_ms(ms: int | None) -> str:
    if ms is None:
        return ""
    from datetime import datetime, timezone

    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def cache_key(event: dict[str, Any], symbol: str, interval: str, timeout_hours: float) -> str:
    start_ms = ceil_to_interval_ms(event["_news_dt"], INTERVAL_MS[interval])
    end_ms = start_ms + int(timeout_hours * 60 * 60 * 1000)
    return f"{symbol}:{interval}:{start_ms}:{end_ms}"


def pct_or_blank(value: float | None) -> float | str:
    return "" if value is None else value * 100


def minutes_to_bars(minutes: int | float, interval: str) -> int:
    interval_minutes = INTERVAL_MS[interval] / 60_000
    return int(round(float(minutes) / interval_minutes))


def strategy_variants() -> list[dict[str, Any]]:
    variants: list[dict[str, Any]] = [
        {
            "strategy_id": "baseline_sl0p7_tr1p5_be1p0",
            "hypothesis_group": "baseline",
            "mode": "managed",
            "sl_pct": 0.007,
            "trailing_pct": 0.015,
            "breakeven_trigger_pct": 0.010,
            "entry_delay_minutes": 0,
            "stop_warmup_minutes": 0,
            "note": "Previous core rules: SL 0.7%, trailing 1.5%, BE 1.0%.",
        },
        {
            "strategy_id": "control_hold_12h_no_stop",
            "hypothesis_group": "control",
            "mode": "hold",
            "sl_pct": None,
            "trailing_pct": None,
            "breakeven_trigger_pct": None,
            "entry_delay_minutes": 0,
            "stop_warmup_minutes": 0,
            "note": "Control: enter on news and hold until the end of the 12h window without SL/trailing.",
        },
    ]

    for sl_pct in [0.010, 0.015, 0.020, 0.025, 0.030]:
        variants.append(
            {
                "strategy_id": f"fixed_sl{sl_pct * 100:.1f}_tr1p5_be1p0".replace(".", "p"),
                "hypothesis_group": "fixed_sl_grid",
                "mode": "managed",
                "sl_pct": sl_pct,
                "trailing_pct": 0.015,
                "breakeven_trigger_pct": 0.010,
                "entry_delay_minutes": 0,
                "stop_warmup_minutes": 0,
                "note": "Tests whether the baseline stop is too tight for news volatility.",
            }
        )

    for trailing_pct in [0.010, 0.015, 0.020, 0.025, 0.030]:
        variants.append(
            {
                "strategy_id": f"trailing{trailing_pct * 100:.1f}_sl1p5_be1p0".replace(".", "p"),
                "hypothesis_group": "trailing_grid",
                "mode": "managed",
                "sl_pct": 0.015,
                "trailing_pct": trailing_pct,
                "breakeven_trigger_pct": 0.010,
                "entry_delay_minutes": 0,
                "stop_warmup_minutes": 0,
                "note": "Tests whether trailing profit capture is too tight or too loose.",
            }
        )

    for be_pct in [None, 0.005, 0.008, 0.010, 0.015, 0.020]:
        be_label = "none" if be_pct is None else f"{be_pct * 100:.1f}".replace(".", "p")
        variants.append(
            {
                "strategy_id": f"breakeven_{be_label}_sl1p5_tr1p5",
                "hypothesis_group": "breakeven_grid",
                "mode": "managed",
                "sl_pct": 0.015,
                "trailing_pct": 0.015,
                "breakeven_trigger_pct": be_pct,
                "entry_delay_minutes": 0,
                "stop_warmup_minutes": 0,
                "note": "Tests how quickly the stop should move to breakeven.",
            }
        )

    for entry_delay_minutes in [15, 30, 60]:
        variants.append(
            {
                "strategy_id": f"entry_delay_{entry_delay_minutes}m_sl1p5_tr1p5_be1p0",
                "hypothesis_group": "entry_delay_grid",
                "mode": "managed",
                "sl_pct": 0.015,
                "trailing_pct": 0.015,
                "breakeven_trigger_pct": 0.010,
                "entry_delay_minutes": entry_delay_minutes,
                "stop_warmup_minutes": 0,
                "note": "Tests avoiding the first post-news whipsaw; horizon is the remaining part of the original 12h window.",
            }
        )

    for warmup_minutes in [15, 30]:
        variants.append(
            {
                "strategy_id": f"diagnostic_stop_warmup_{warmup_minutes}m_sl0p7_tr1p5_be1p0",
                "hypothesis_group": "diagnostic_stop_warmup",
                "mode": "managed",
                "sl_pct": 0.007,
                "trailing_pct": 0.015,
                "breakeven_trigger_pct": 0.010,
                "entry_delay_minutes": 0,
                "stop_warmup_minutes": warmup_minutes,
                "note": "Diagnostic only: disables stop exits during the first bars to isolate early whipsaw impact.",
            }
        )

    return variants


def filter_honest_events(events: list[dict[str, Any]], max_lead_minutes: float = 180.0) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    filtered: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for event in events:
        source_url = str(event.get("source_url", "")).strip()
        delay = event.get("news_delay_minutes", "")
        if source_url.lower() in GENERIC_SOURCE_URLS:
            skipped.append({"rank": event.get("rank", ""), "reason": "honest_filter_generic_source_url", "source_url": source_url})
            continue
        if delay == "":
            skipped.append({"rank": event.get("rank", ""), "reason": "honest_filter_missing_news_delay", "source_url": source_url})
            continue
        delay_float = float(delay)
        if delay_float > 0:
            skipped.append({"rank": event.get("rank", ""), "reason": "honest_filter_post_factum_news", "news_delay_minutes": delay_float, "source_url": source_url})
            continue
        if delay_float < -max_lead_minutes:
            skipped.append({"rank": event.get("rank", ""), "reason": "honest_filter_news_too_early", "news_delay_minutes": delay_float, "source_url": source_url})
            continue
        filtered.append(event)

    best_by_pair: dict[tuple[str, str], dict[str, Any]] = {}
    for event in filtered:
        pair = (str(event.get("source_url", "")).strip().lower(), str(event.get("news_time_utc", "")).strip())
        current = best_by_pair.get(pair)
        if current is None:
            best_by_pair[pair] = event
            continue
        current_delay = abs(float(current.get("news_delay_minutes", 10**9)))
        event_delay = abs(float(event.get("news_delay_minutes", 10**9)))
        if event_delay < current_delay:
            skipped.append({"rank": current.get("rank", ""), "reason": "honest_filter_duplicate_news_pair", "source_url": current.get("source_url", ""), "news_time_utc": current.get("news_time_utc", "")})
            best_by_pair[pair] = event
        else:
            skipped.append({"rank": event.get("rank", ""), "reason": "honest_filter_duplicate_news_pair", "source_url": event.get("source_url", ""), "news_time_utc": event.get("news_time_utc", "")})

    deduped = sorted(best_by_pair.values(), key=lambda item: (item["_news_dt"], int(float(item["rank"])) if str(item["rank"]).strip() else 10**9))
    return deduped, skipped


def result_fields(pnl_pct: float) -> dict[str, Any]:
    if pnl_pct > 0:
        return {"result": "SUCCESS", "success_binary": 1}
    if pnl_pct < 0:
        return {"result": "FAIL", "success_binary": 0}
    return {"result": "FLAT", "success_binary": ""}


def make_trade_result(
    entry: float,
    exit_price: float,
    entry_time: int,
    exit_time: int,
    pnl_pct: float,
    exit_reason: str,
    bars_used: int,
    max_favorable_pct: float,
    max_adverse_pct: float,
    peak: float,
    trough: float,
) -> dict[str, Any]:
    return {
        "entry_price": entry,
        "exit_price": exit_price,
        "entry_time_utc": iso_ms(entry_time),
        "exit_time_utc": iso_ms(exit_time),
        "entry_time_ms": entry_time,
        "exit_time_ms": exit_time,
        "pnl_pct": pnl_pct,
        "exit_reason": exit_reason,
        "bars_used": bars_used,
        "hold_hours": (exit_time - entry_time) / 1000 / 60 / 60,
        "max_favorable_pct": max_favorable_pct,
        "max_adverse_pct": max_adverse_pct,
        "peak_price": peak,
        "trough_price": trough,
    }


def simulate_hold(candles: list[dict[str, Any]], direction: str, entry_delay_bars: int = 0) -> dict[str, Any]:
    window = candles[entry_delay_bars:]
    if not window:
        raise ValueError("No candles after entry delay")
    entry = float(window[0]["open"])
    entry_time = int(window[0]["open_time"])
    peak = max(float(candle["high"]) for candle in window)
    trough = min(float(candle["low"]) for candle in window)
    exit_price = float(window[-1]["close"])
    exit_time = int(window[-1]["close_time"])
    if direction == "LONG":
        pnl_pct = (exit_price / entry - 1) * 100
        max_favorable_pct = (peak / entry - 1) * 100
        max_adverse_pct = (trough / entry - 1) * 100
    else:
        pnl_pct = (entry - exit_price) / entry * 100
        max_favorable_pct = (entry - trough) / entry * 100
        max_adverse_pct = (entry - peak) / entry * 100
    reason = "HOLD_12H_WIN" if pnl_pct > 0 else "HOLD_12H_LOSS" if pnl_pct < 0 else "HOLD_12H_FLAT"
    return make_trade_result(entry, exit_price, entry_time, exit_time, pnl_pct, reason, len(window), max_favorable_pct, max_adverse_pct, peak, trough)


def simulate_managed(
    candles: list[dict[str, Any]],
    direction: str,
    sl_pct: float,
    trailing_pct: float | None,
    breakeven_trigger_pct: float | None,
    entry_delay_bars: int = 0,
    stop_warmup_bars: int = 0,
) -> dict[str, Any]:
    window = candles[entry_delay_bars:]
    if not window:
        raise ValueError("No candles after entry delay")

    entry = float(window[0]["open"])
    entry_time = int(window[0]["open_time"])
    active_stop = entry * (1 - sl_pct) if direction == "LONG" else entry * (1 + sl_pct)
    peak = entry
    trough = entry
    max_favorable_pct = 0.0
    max_adverse_pct = 0.0
    breakeven_activated = False

    for idx, candle in enumerate(window, start=1):
        high = float(candle["high"])
        low = float(candle["low"])
        open_time = int(candle["open_time"])

        if direction == "LONG":
            peak = max(peak, high)
            trough = min(trough, low)
            max_favorable_pct = max(max_favorable_pct, (peak / entry - 1) * 100)
            max_adverse_pct = min(max_adverse_pct, (trough / entry - 1) * 100)

            if breakeven_trigger_pct is not None and not breakeven_activated and high >= entry * (1 + breakeven_trigger_pct):
                breakeven_activated = True
                active_stop = max(active_stop, entry)

            if trailing_pct is not None:
                trailing_stop = peak * (1 - trailing_pct)
                if trailing_stop > entry:
                    active_stop = max(active_stop, trailing_stop)

            if idx > stop_warmup_bars and low <= active_stop:
                exit_price = active_stop
                pnl_pct = (exit_price / entry - 1) * 100
                if breakeven_activated and abs(exit_price - entry) < 1e-9:
                    reason = "BREAKEVEN_SL"
                elif exit_price > entry:
                    reason = "TRAILING_TP"
                else:
                    reason = "SL"
                return make_trade_result(entry, exit_price, entry_time, open_time, pnl_pct, reason, idx, max_favorable_pct, max_adverse_pct, peak, trough)

        elif direction == "SHORT":
            peak = max(peak, high)
            trough = min(trough, low)
            max_favorable_pct = max(max_favorable_pct, (entry - trough) / entry * 100)
            max_adverse_pct = min(max_adverse_pct, (entry - peak) / entry * 100)

            if breakeven_trigger_pct is not None and not breakeven_activated and low <= entry * (1 - breakeven_trigger_pct):
                breakeven_activated = True
                active_stop = min(active_stop, entry)

            if trailing_pct is not None:
                trailing_stop = trough * (1 + trailing_pct)
                if trailing_stop < entry:
                    active_stop = min(active_stop, trailing_stop)

            if idx > stop_warmup_bars and high >= active_stop:
                exit_price = active_stop
                pnl_pct = (entry - exit_price) / entry * 100
                if breakeven_activated and abs(exit_price - entry) < 1e-9:
                    reason = "BREAKEVEN_SL"
                elif exit_price < entry:
                    reason = "TRAILING_TP"
                else:
                    reason = "SL"
                return make_trade_result(entry, exit_price, entry_time, open_time, pnl_pct, reason, idx, max_favorable_pct, max_adverse_pct, peak, trough)
        else:
            raise ValueError(f"Unsupported direction: {direction}")

    exit_price = float(window[-1]["close"])
    exit_time = int(window[-1]["close_time"])
    pnl_pct = (exit_price / entry - 1) * 100 if direction == "LONG" else (entry - exit_price) / entry * 100
    reason = "TIMEOUT_WIN" if pnl_pct > 0 else "TIMEOUT_LOSS" if pnl_pct < 0 else "TIMEOUT_FLAT"
    return make_trade_result(entry, exit_price, entry_time, exit_time, pnl_pct, reason, len(window), max_favorable_pct, max_adverse_pct, peak, trough)


def simulate_variant(event: dict[str, Any], candles: list[dict[str, Any]], variant: dict[str, Any], interval: str) -> dict[str, Any]:
    entry_delay_bars = minutes_to_bars(variant.get("entry_delay_minutes", 0), interval)
    stop_warmup_bars = minutes_to_bars(variant.get("stop_warmup_minutes", 0), interval)
    if variant["mode"] == "hold":
        trade = simulate_hold(candles, event["direction"], entry_delay_bars)
    else:
        trade = simulate_managed(
            candles,
            event["direction"],
            float(variant["sl_pct"]),
            variant.get("trailing_pct"),
            variant.get("breakeven_trigger_pct"),
            entry_delay_bars,
            stop_warmup_bars,
        )
    clean_event = {key: value for key, value in event.items() if not key.startswith("_")}
    return {
        **clean_event,
        **trade,
        "strategy_id": variant["strategy_id"],
        "hypothesis_group": variant["hypothesis_group"],
        "sl_pct": pct_or_blank(variant.get("sl_pct")),
        "trailing_pct": pct_or_blank(variant.get("trailing_pct")),
        "breakeven_trigger_pct": pct_or_blank(variant.get("breakeven_trigger_pct")),
        "entry_delay_minutes": int(variant.get("entry_delay_minutes", 0)),
        "stop_warmup_minutes": int(variant.get("stop_warmup_minutes", 0)),
        "note": variant.get("note", ""),
        **result_fields(float(trade["pnl_pct"])),
    }


def summarize_rows(rows: list[dict[str, Any]], variant: dict[str, Any], sample_type: str) -> dict[str, Any]:
    total = len(rows)
    pnls = [float(row["pnl_pct"]) for row in rows]
    positives = [pnl for pnl in pnls if pnl > 0]
    negatives = [pnl for pnl in pnls if pnl < 0]
    counts = Counter(row["exit_reason"] for row in rows)

    peak_balance = START_BALANCE
    max_drawdown = 0.0
    for row in rows:
        balance = float(row["balance_after"])
        peak_balance = max(peak_balance, balance)
        if peak_balance:
            max_drawdown = min(max_drawdown, (balance / peak_balance - 1) * 100)

    gross_profit = sum(positives)
    gross_loss = abs(sum(negatives))
    avg_win = statistics.mean(positives) if positives else 0.0
    avg_loss = statistics.mean(negatives) if negatives else 0.0

    return {
        "rank_by_portfolio_return": "",
        "strategy_id": variant["strategy_id"],
        "hypothesis_group": variant["hypothesis_group"],
        "sample_type": sample_type,
        "sl_pct": pct_or_blank(variant.get("sl_pct")),
        "trailing_pct": pct_or_blank(variant.get("trailing_pct")),
        "breakeven_trigger_pct": pct_or_blank(variant.get("breakeven_trigger_pct")),
        "entry_delay_minutes": int(variant.get("entry_delay_minutes", 0)),
        "stop_warmup_minutes": int(variant.get("stop_warmup_minutes", 0)),
        "trades": total,
        "positive_trades": len(positives),
        "negative_trades": len(negatives),
        "flat_trades": sum(1 for pnl in pnls if abs(pnl) < 1e-12),
        "positive_rate_pct": len(positives) / total * 100 if total else 0.0,
        "nonnegative_rate_pct": (total - len(negatives)) / total * 100 if total else 0.0,
        "avg_pnl_pct": statistics.mean(pnls) if pnls else 0.0,
        "median_pnl_pct": statistics.median(pnls) if pnls else 0.0,
        "sum_pnl_pct": sum(pnls),
        "avg_win_pct": avg_win,
        "avg_loss_pct": avg_loss,
        "payoff_ratio": abs(avg_win / avg_loss) if avg_loss else "",
        "profit_factor": gross_profit / gross_loss if gross_loss else "",
        "final_balance": float(rows[-1]["balance_after"]) if rows else START_BALANCE,
        "total_return_pct": (float(rows[-1]["balance_after"]) / START_BALANCE - 1) * 100 if rows else 0.0,
        "max_drawdown_pct": max_drawdown,
        "sl_exits": counts.get("SL", 0),
        "trailing_tp_exits": counts.get("TRAILING_TP", 0),
        "breakeven_exits": counts.get("BREAKEVEN_SL", 0),
        "timeout_or_hold_exits": sum(value for reason, value in counts.items() if reason.startswith("TIMEOUT") or reason.startswith("HOLD")),
        "bars1_exits": sum(1 for row in rows if int(row["bars_used"]) == 1),
        "bars2_exits": sum(1 for row in rows if int(row["bars_used"]) <= 2),
        "avg_hold_hours": statistics.mean(float(row["hold_hours"]) for row in rows) if rows else 0.0,
        "median_hold_hours": statistics.median(float(row["hold_hours"]) for row in rows) if rows else 0.0,
        "avg_max_favorable_pct": statistics.mean(float(row["max_favorable_pct"]) for row in rows) if rows else 0.0,
        "avg_max_adverse_pct": statistics.mean(float(row["max_adverse_pct"]) for row in rows) if rows else 0.0,
        "note": variant.get("note", ""),
    }


def baseline_sl_recovery(rows: list[dict[str, Any]], candles_by_rank: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    for row in rows:
        if row["exit_reason"] != "SL":
            continue
        candles = candles_by_rank[str(row["rank"])]
        exit_ms = int(row["exit_time_ms"])
        future = [candle for candle in candles if int(candle["open_time"]) > exit_ms]
        if not future:
            future = [candles[-1]]
        entry = float(row["entry_price"])
        if row["direction"] == "LONG":
            future_mfe = (max(float(c["high"]) for c in future) / entry - 1) * 100
            close_pnl = (float(candles[-1]["close"]) / entry - 1) * 100
        else:
            future_mfe = (entry - min(float(c["low"]) for c in future)) / entry * 100
            close_pnl = (entry - float(candles[-1]["close"])) / entry * 100
        output.append(
            {
                "rank": row.get("rank", ""),
                "event": row.get("event", ""),
                "direction": row.get("direction", ""),
                "news_time_utc": row.get("news_time_utc", ""),
                "entry_time_utc": row.get("entry_time_utc", ""),
                "exit_time_utc": row.get("exit_time_utc", ""),
                "pnl_pct": row.get("pnl_pct", ""),
                "future_max_favorable_after_exit_pct": future_mfe,
                "future_12h_close_pnl_pct": close_pnl,
                "future_reached_0p5pct": int(future_mfe >= 0.5),
                "future_reached_1p0pct": int(future_mfe >= 1.0),
                "future_reached_1p5pct": int(future_mfe >= 1.5),
                "event_type": row.get("event_type", ""),
                "source": row.get("source", ""),
                "source_url": row.get("source_url", ""),
            }
        )
    output.sort(key=lambda item: float(item["future_max_favorable_after_exit_pct"]), reverse=True)
    return output


def compact_trade(row: dict[str, Any], portfolio_selected: bool) -> dict[str, Any]:
    return {column: row.get(column, "") for column in TRADE_COLUMNS} | {"portfolio_selected": int(portfolio_selected)}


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
            elif isinstance(value, bool):
                worksheet.write_number(row_idx, col_idx, int(value), num_fmt)
            elif isinstance(value, (int, float)) and value != "":
                fmt = price_fmt if column in {"entry_price", "exit_price", "final_balance"} else num_fmt
                worksheet.write_number(row_idx, col_idx, float(value), fmt)
            else:
                fmt = wrap_fmt if column in {"event", "source_url", "note"} else None
                worksheet.write(row_idx, col_idx, value, fmt)

    worksheet.freeze_panes(1, 0)
    if rows:
        worksheet.autofilter(0, 0, len(rows), max(0, len(columns) - 1))
    for col_idx, column in enumerate(columns):
        width = 14
        if column in {"event", "source_url", "note"}:
            width = 55
        elif column.endswith("_utc"):
            width = 21
        elif column in {"strategy_id"}:
            width = 38
        elif column in {"hypothesis_group", "exit_reason", "event_type"}:
            width = 22
        worksheet.set_column(col_idx, col_idx, width)


def default_cache_path(interval: str) -> str:
    suffix = "_1m" if interval == "1m" else ""
    return str(runtime_file(f"btc_news_event_12h_candle_cache{suffix}.json"))


def default_output_path(interval: str) -> str:
    return str(runtime_file(f"btc_news_event_risk_management_experiment_{interval}.xlsx"))


def write_methodology(
    workbook: xlsxwriter.Workbook,
    linked_events: int,
    variants_count: int,
    interval: str,
    event_filter: str,
    honest_max_lead_minutes: float,
) -> None:
    worksheet = workbook.add_worksheet("methodology")
    bold = workbook.add_format({"bold": True})
    wrap = workbook.add_format({"text_wrap": True, "valign": "top"})
    rows = [
        ("linked_events", linked_events),
        ("variants", variants_count),
        ("event_filter", event_filter),
        ("honest_max_lead_minutes", honest_max_lead_minutes if event_filter == "honest" else ""),
        ("honest_filter_rule", "non-generic URL, news_time <= event_time, news no more than max_lead before event, dedupe by source_url + news_time" if event_filter == "honest" else ""),
        ("price_data", f"Cached Binance BTCUSDT {interval} candles, 12h after news_time_utc."),
        ("signal", "Oracle/proxy signal from the dataset: not a live independent LLM classification yet."),
        ("portfolio", "single_position_portfolio selects the next trade only after the previous selected trade has exited."),
        ("baseline_hypothesis", "Low winrate may come from SL 0.7% being too tight during the first post-news volatility."),
        ("diagnostic_warning", "stop_warmup variants intentionally disable early exits and are not directly executable exchange stop strategies."),
        ("next_precision_step", "Use 1m candles for final execution simulation because wider candles cannot reveal intrabar high/low order."),
    ]
    for row_idx, (key, value) in enumerate(rows):
        worksheet.write(row_idx, 0, key, bold)
        worksheet.write(row_idx, 1, value, wrap)
    worksheet.set_column(0, 0, 24)
    worksheet.set_column(1, 1, 120)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", default=str(runtime_file("btc_events_variant_2_recommended_multihorizon_enriched_sources.xlsx")))
    parser.add_argument("--cache-json")
    parser.add_argument("--output")
    parser.add_argument("--symbol", default="BTCUSDT")
    parser.add_argument("--interval", default="15m", choices=sorted(INTERVAL_MS))
    parser.add_argument("--timeout-hours", type=float, default=12.0)
    parser.add_argument("--event-filter", default="all", choices=["all", "honest"])
    parser.add_argument("--honest-max-lead-minutes", type=float, default=180.0)
    parser.add_argument("--strategy-ids", nargs="*")
    args = parser.parse_args()
    if args.cache_json is None:
        args.cache_json = default_cache_path(args.interval)
    if args.output is None:
        args.output = default_output_path(args.interval)

    input_path = Path(args.input)
    cache_path = Path(args.cache_json)
    output_path = Path(args.output)

    events, skipped = prepare_linked_events(read_xlsx_first_sheet(input_path))
    if args.event_filter == "honest":
        events, honest_skipped = filter_honest_events(events, args.honest_max_lead_minutes)
        skipped.extend(honest_skipped)
    cache = json.loads(cache_path.read_text(encoding="utf-8"))
    variants = strategy_variants()
    if args.strategy_ids:
        allowed = set(args.strategy_ids)
        variants = [variant for variant in variants if variant["strategy_id"] in allowed]
        missing = sorted(allowed - {variant["strategy_id"] for variant in variants})
        if missing:
            raise SystemExit(f"Unknown strategy_id(s): {', '.join(missing)}")

    candles_by_rank: dict[str, list[dict[str, Any]]] = {}
    for event in events:
        key = cache_key(event, args.symbol, args.interval, args.timeout_hours)
        candles = cache.get(key, [])
        if not candles:
            skipped.append({"rank": event.get("rank", ""), "reason": "missing_cached_candles"})
            continue
        candles_by_rank[str(event["rank"])] = candles

    summary_rows: list[dict[str, Any]] = []
    trade_rows: list[dict[str, Any]] = []
    best_candidate_rows: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
    baseline_independent: list[dict[str, Any]] = []

    for variant in variants:
        raw_rows: list[dict[str, Any]] = []
        for event in events:
            candles = candles_by_rank.get(str(event["rank"]))
            if not candles:
                continue
            raw_rows.append(simulate_variant(event, candles, variant, args.interval))

        selected = select_non_overlapping(raw_rows)
        selected_keys = {(row["rank"], row["entry_time_utc"], row["strategy_id"]) for row in selected}
        independent = add_balances([{**row, "sample_type": "independent_all_trades"} for row in raw_rows])
        portfolio = add_balances([{**row, "sample_type": "single_position_portfolio"} for row in selected])

        summary_rows.append(summarize_rows(independent, variant, "independent_all_trades"))
        summary_rows.append(summarize_rows(portfolio, variant, "single_position_portfolio"))
        best_candidate_rows.append((variant, portfolio))

        if variant["strategy_id"] == "baseline_sl0p7_tr1p5_be1p0":
            baseline_independent = independent

        for row in independent:
            trade_rows.append(compact_trade(row, (row["rank"], row["entry_time_utc"], row["strategy_id"]) in selected_keys))

    portfolio_summaries = [row for row in summary_rows if row["sample_type"] == "single_position_portfolio"]
    ranked = sorted(portfolio_summaries, key=lambda row: (float(row["total_return_pct"]), float(row["profit_factor"] or 0)), reverse=True)
    rank_map = {row["strategy_id"]: rank for rank, row in enumerate(ranked, start=1)}
    for row in summary_rows:
        if row["sample_type"] == "single_position_portfolio":
            row["rank_by_portfolio_return"] = rank_map[row["strategy_id"]]

    top_strategy_id = ranked[0]["strategy_id"] if ranked else ""
    top_trades = [row for row in trade_rows if row["strategy_id"] == top_strategy_id]
    baseline_trades = [row for row in trade_rows if row["strategy_id"] == "baseline_sl0p7_tr1p5_be1p0"]
    recovery_rows = baseline_sl_recovery(baseline_independent, candles_by_rank)

    workbook = xlsxwriter.Workbook(str(output_path))
    write_sheet(workbook, "summary_all", sorted(summary_rows, key=lambda row: (row["sample_type"], row["rank_by_portfolio_return"] or 999, row["strategy_id"])), SUMMARY_COLUMNS)
    write_sheet(workbook, "portfolio_ranking", ranked, SUMMARY_COLUMNS)
    write_sheet(workbook, "trades_best_strategy", top_trades, TRADE_COLUMNS)
    write_sheet(workbook, "trades_baseline", baseline_trades, TRADE_COLUMNS)
    write_sheet(workbook, "all_trades_long", trade_rows, TRADE_COLUMNS)
    write_sheet(workbook, "baseline_sl_recovery", recovery_rows, RECOVERY_COLUMNS)
    write_sheet(workbook, "skipped_rows", skipped, sorted({key for row in skipped for key in row}))
    write_methodology(workbook, len(events), len(variants), args.interval, args.event_filter, args.honest_max_lead_minutes)
    workbook.close()

    summary_json = output_path.with_suffix(".summary.json")
    summary_json.write_text(json.dumps(ranked, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {output_path}")
    print(f"wrote {summary_json}")
    print(f"variants={len(variants)} linked_events={len(events)} top_strategy={top_strategy_id}")


if __name__ == "__main__":
    main()
