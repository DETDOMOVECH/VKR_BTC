"""Backtest linked BTC news events with the old trailing-stop mechanics.

This script treats the event row's price-derived signal as an oracle proxy for
an LLM news decision. Entry is anchored to news_time_utc, using the first 15m
Binance BTCUSDT candle at or after that timestamp. The trade is simulated for a
12 hour maximum hold with:

  - fixed stop loss: 0.7%
  - trailing stop: 1.5%
  - breakeven trigger scenarios: 0.5%, 0.8%, 1.0%
  - no fees and no slippage
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import time
import zipfile
from collections import defaultdict
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET

import xlsxwriter

from project_paths import runtime_file


BINANCE_KLINES_URLS = [
    "https://api.binance.com/api/v3/klines",
    "https://api1.binance.com/api/v3/klines",
    "https://data-api.binance.vision/api/v3/klines",
]

INTERVAL_MS = {
    "1m": 60 * 1000,
    "15m": 15 * 60 * 1000,
    "1h": 60 * 60 * 1000,
}

MAX_KLINES_PER_REQUEST = 1000
USER_AGENT = "BTC news event backtest research"
START_BALANCE = 100.0

EVENT_COLUMNS = [
    "rank",
    "event_time_utc",
    "news_time_utc",
    "news_delay_minutes",
    "signal",
    "direction",
    "event_type",
    "event",
    "source",
    "source_type",
    "source_url",
    "move_pct",
    "original_entry_price",
]

TRADE_COLUMNS = [
    "scenario",
    "sample_type",
    "breakeven_trigger_pct",
    *EVENT_COLUMNS,
    "entry_time_utc",
    "exit_time_utc",
    "entry_price",
    "exit_price",
    "pnl_pct",
    "outcome",
    "exit_reason",
    "bars_used",
    "hold_hours",
    "max_favorable_pct",
    "max_adverse_pct",
    "breakeven_activated",
    "breakeven_time_utc",
    "peak_price",
    "trough_price",
    "balance_after",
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
    "long_trades",
    "short_trades",
    "win_rate_pct",
    "avg_pnl_pct",
    "median_pnl_pct",
    "sum_pnl_pct",
    "profit_factor",
    "final_balance",
    "total_return_pct",
    "max_drawdown_pct",
    "avg_max_favorable_pct",
    "avg_max_adverse_pct",
    "first_entry_utc",
    "last_exit_utc",
]


def col_letters_to_index(letters: str) -> int:
    value = 0
    for char in letters:
        if char.isalpha():
            value = value * 26 + (ord(char.upper()) - ord("A") + 1)
    return value - 1


def read_xlsx_first_sheet(path: Path) -> list[dict[str, Any]]:
    ns = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(path) as archive:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in archive.namelist():
            root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
            for item in root.findall("x:si", ns):
                shared.append("".join(node.text or "" for node in item.findall(".//x:t", ns)))

        sheet_names = [name for name in archive.namelist() if name.startswith("xl/worksheets/sheet") and name.endswith(".xml")]
        if not sheet_names:
            raise ValueError(f"No worksheet found in {path}")
        sheet_name = sorted(sheet_names)[0]
        root = ET.fromstring(archive.read(sheet_name))

    rows_by_number: dict[int, dict[int, Any]] = {}
    for row in root.findall(".//x:sheetData/x:row", ns):
        row_num = int(row.attrib.get("r", "0"))
        values: dict[int, Any] = {}
        for cell in row.findall("x:c", ns):
            ref = cell.attrib.get("r", "")
            letters = "".join(ch for ch in ref if ch.isalpha())
            if not letters:
                continue
            col_idx = col_letters_to_index(letters)
            cell_type = cell.attrib.get("t", "")
            value_node = cell.find("x:v", ns)
            if cell_type == "s" and value_node is not None:
                idx = int(value_node.text or "0")
                value: Any = shared[idx] if idx < len(shared) else ""
            elif cell_type == "inlineStr":
                value = "".join(node.text or "" for node in cell.findall(".//x:t", ns))
            elif value_node is not None:
                value = value_node.text or ""
            else:
                value = ""
            values[col_idx] = value
        rows_by_number[row_num] = values

    if not rows_by_number:
        return []
    header_row = rows_by_number[min(rows_by_number)]
    max_col = max(header_row) if header_row else -1
    headers = [str(header_row.get(idx, "")).strip() for idx in range(max_col + 1)]
    records: list[dict[str, Any]] = []
    for row_num in sorted(num for num in rows_by_number if num != min(rows_by_number)):
        values = rows_by_number[row_num]
        record = {headers[idx]: values.get(idx, "") for idx in range(len(headers)) if headers[idx]}
        if any(str(value).strip() for value in record.values()):
            records.append(record)
    return records


def parse_utc(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        # Excel serial date fallback.
        return (datetime(1899, 12, 30, tzinfo=timezone.utc) + timedelta(days=float(value))).astimezone(timezone.utc)
    cleaned = str(value).strip()
    if not cleaned:
        return None
    try:
        as_float = float(cleaned)
        if 25000 < as_float < 60000:
            return datetime(1899, 12, 30, tzinfo=timezone.utc) + timedelta(days=as_float)
    except ValueError:
        pass
    if len(cleaned) == 10 and cleaned[4] == "-" and cleaned[7] == "-":
        cleaned = f"{cleaned}T00:00:00Z"
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def dt_to_ms(dt: datetime) -> int:
    return int(dt.astimezone(timezone.utc).timestamp() * 1000)


def iso_ms(ms: int | None) -> str:
    if ms is None:
        return ""
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def iso_dt(dt: datetime | None) -> str:
    if dt is None:
        return ""
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def round_num(value: Any, digits: int = 6) -> Any:
    try:
        as_float = float(value)
    except (TypeError, ValueError):
        return value
    if math.isnan(as_float) or math.isinf(as_float):
        return ""
    return round(as_float, digits)


def ceil_to_interval_ms(dt: datetime, interval_ms: int) -> int:
    value = dt_to_ms(dt)
    return ((value + interval_ms - 1) // interval_ms) * interval_ms


def fetch_klines_page(
    symbol: str,
    interval: str,
    start_ms: int,
    end_ms: int,
    limit: int = MAX_KLINES_PER_REQUEST,
    retries: int = 3,
) -> list[list[Any]]:
    params = {
        "symbol": symbol,
        "interval": interval,
        "startTime": str(start_ms),
        "endTime": str(end_ms),
        "limit": str(limit),
    }
    query = urlencode(params)
    last_error: Exception | None = None

    for url_base in BINANCE_KLINES_URLS:
        url = f"{url_base}?{query}"
        for attempt in range(1, retries + 1):
            try:
                request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
                with urlopen(request, timeout=45) as response:
                    payload = response.read().decode("utf-8")
                data = json.loads(payload)
                if isinstance(data, dict) and data.get("code"):
                    raise RuntimeError(f"Binance error {data.get('code')}: {data.get('msg')}")
                return data
            except Exception as exc:  # pragma: no cover - network retry path
                last_error = exc
                if attempt < retries:
                    time.sleep(1.5 * attempt)

    raise RuntimeError(f"Binance kline request failed: {last_error}")


def fetch_klines(
    symbol: str,
    interval: str,
    start_ms: int,
    end_ms: int,
    sleep_seconds: float,
) -> tuple[list[list[Any]], int]:
    interval_ms = INTERVAL_MS[interval]
    candles: list[list[Any]] = []
    next_start = start_ms
    requests = 0

    while next_start < end_ms:
        page_end = min(end_ms - 1, next_start + interval_ms * MAX_KLINES_PER_REQUEST - 1)
        page = fetch_klines_page(symbol, interval, next_start, page_end)
        requests += 1
        if not page:
            break
        candles.extend(page)
        last_open_time = int(page[-1][0])
        advanced = last_open_time + interval_ms
        if advanced <= next_start:
            break
        next_start = advanced
        if sleep_seconds:
            time.sleep(sleep_seconds)

    deduped: dict[int, list[Any]] = {}
    for candle in candles:
        deduped[int(candle[0])] = candle
    return [deduped[key] for key in sorted(deduped)], requests


def candle_to_dict(kline: list[Any]) -> dict[str, Any]:
    return {
        "open_time": int(kline[0]),
        "open": float(kline[1]),
        "high": float(kline[2]),
        "low": float(kline[3]),
        "close": float(kline[4]),
        "volume": float(kline[5]),
        "close_time": int(kline[6]),
        "quote_volume": float(kline[7]),
        "trades": int(kline[8]),
    }


def normalize_signal(value: Any) -> str:
    signal = str(value).strip().upper()
    if signal in {"BULL", "BULLISH", "LONG"}:
        return "LONG"
    if signal in {"BEAR", "BEARISH", "SHORT"}:
        return "SHORT"
    return ""


def prepare_linked_events(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    events: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for idx, row in enumerate(rows, start=1):
        source_url = str(row.get("source_url", "")).strip()
        event = str(row.get("event", "")).strip()
        if not source_url or source_url.upper() == "UNKNOWN":
            skipped.append({"row_number": idx + 1, "reason": "missing_source_url", "rank": row.get("rank", ""), "event": event})
            continue
        if not event or event.upper() == "UNKNOWN":
            skipped.append({"row_number": idx + 1, "reason": "missing_event", "rank": row.get("rank", ""), "source_url": source_url})
            continue

        news_time = parse_utc(row.get("news_time_utc"))
        event_time = parse_utc(row.get("event_time_utc"))
        if news_time is None:
            skipped.append({"row_number": idx + 1, "reason": "missing_or_bad_news_time_utc", "rank": row.get("rank", ""), "source_url": source_url})
            continue
        direction = normalize_signal(row.get("signal", ""))
        if not direction:
            skipped.append({"row_number": idx + 1, "reason": "bad_signal", "rank": row.get("rank", ""), "source_url": source_url, "signal": row.get("signal", "")})
            continue

        news_delay = ""
        if event_time is not None:
            news_delay = round((news_time - event_time).total_seconds() / 60, 3)

        events.append(
            {
                "rank": row.get("rank", ""),
                "event_time_utc": iso_dt(event_time),
                "news_time_utc": iso_dt(news_time),
                "news_delay_minutes": news_delay,
                "signal": str(row.get("signal", "")).strip().upper(),
                "direction": direction,
                "event_type": str(row.get("event_type", "")).strip(),
                "event": event,
                "source": str(row.get("source", "")).strip(),
                "source_type": str(row.get("source_type", "")).strip(),
                "source_url": source_url,
                "move_pct": row.get("move_pct", ""),
                "original_entry_price": row.get("entry_price", ""),
                "_news_dt": news_time,
            }
        )
    events.sort(key=lambda item: (item["_news_dt"], int(float(item["rank"])) if str(item["rank"]).strip() else 10**9))
    return events, skipped


def trade_result(
    entry: float,
    exit_price: float,
    entry_time: int,
    exit_time: int,
    pnl_pct: float,
    outcome: str,
    exit_reason: str,
    bars_used: int,
    max_favorable_pct: float,
    max_adverse_pct: float,
    breakeven_activated: bool,
    breakeven_time: int | None,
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
        "outcome": outcome,
        "exit_reason": exit_reason,
        "bars_used": bars_used,
        "hold_hours": (exit_time - entry_time) / 1000 / 60 / 60,
        "max_favorable_pct": max_favorable_pct,
        "max_adverse_pct": max_adverse_pct,
        "breakeven_activated": breakeven_activated,
        "breakeven_time_utc": iso_ms(breakeven_time) if breakeven_time is not None else "",
        "peak_price": peak,
        "trough_price": trough,
    }


def simulate_trade_breakeven(
    candles: list[dict[str, Any]],
    direction: str,
    sl_pct: float,
    trailing_pct: float,
    breakeven_trigger_pct: float,
) -> dict[str, Any]:
    if not candles:
        raise ValueError("No candles for event window")

    entry = float(candles[0]["open"])
    entry_time = int(candles[0]["open_time"])
    initial_stop = entry * (1 - sl_pct) if direction == "LONG" else entry * (1 + sl_pct)
    active_stop = initial_stop

    peak = entry
    trough = entry
    max_favorable_pct = 0.0
    max_adverse_pct = 0.0
    breakeven_activated = False
    breakeven_time: int | None = None

    for idx, candle in enumerate(candles, start=1):
        high = float(candle["high"])
        low = float(candle["low"])
        open_time = int(candle["open_time"])

        if direction == "LONG":
            peak = max(peak, high)
            trough = min(trough, low)
            max_favorable_pct = max(max_favorable_pct, (peak / entry - 1) * 100)
            max_adverse_pct = min(max_adverse_pct, (trough / entry - 1) * 100)

            if not breakeven_activated and high >= entry * (1 + breakeven_trigger_pct):
                breakeven_activated = True
                breakeven_time = open_time
                active_stop = max(active_stop, entry)

            trailing_stop = peak * (1 - trailing_pct)
            if trailing_stop > entry:
                active_stop = max(active_stop, trailing_stop)

            if low <= active_stop:
                exit_price = active_stop
                pnl_pct = (exit_price / entry - 1) * 100
                if breakeven_activated and abs(exit_price - entry) < 1e-9:
                    exit_reason = "BREAKEVEN_SL"
                    outcome = "TIMEOUT" if pnl_pct == 0 else "WIN"
                elif exit_price > entry:
                    exit_reason = "TRAILING_TP"
                    outcome = "WIN"
                else:
                    exit_reason = "SL"
                    outcome = "LOSS"
                return trade_result(entry, exit_price, entry_time, open_time, pnl_pct, outcome, exit_reason, idx, max_favorable_pct, max_adverse_pct, breakeven_activated, breakeven_time, peak, trough)

        elif direction == "SHORT":
            peak = max(peak, high)
            trough = min(trough, low)
            max_favorable_pct = max(max_favorable_pct, (entry - trough) / entry * 100)
            max_adverse_pct = min(max_adverse_pct, (entry - peak) / entry * 100)

            if not breakeven_activated and low <= entry * (1 - breakeven_trigger_pct):
                breakeven_activated = True
                breakeven_time = open_time
                active_stop = min(active_stop, entry)

            trailing_stop = trough * (1 + trailing_pct)
            if trailing_stop < entry:
                active_stop = min(active_stop, trailing_stop)

            if high >= active_stop:
                exit_price = active_stop
                pnl_pct = (entry - exit_price) / entry * 100
                if breakeven_activated and abs(exit_price - entry) < 1e-9:
                    exit_reason = "BREAKEVEN_SL"
                    outcome = "TIMEOUT" if pnl_pct == 0 else "WIN"
                elif exit_price < entry:
                    exit_reason = "TRAILING_TP"
                    outcome = "WIN"
                else:
                    exit_reason = "SL"
                    outcome = "LOSS"
                return trade_result(entry, exit_price, entry_time, open_time, pnl_pct, outcome, exit_reason, idx, max_favorable_pct, max_adverse_pct, breakeven_activated, breakeven_time, peak, trough)
        else:
            raise ValueError(f"Unsupported direction: {direction}")

    exit_price = float(candles[-1]["close"])
    exit_time = int(candles[-1]["close_time"])
    pnl_pct = (exit_price / entry - 1) * 100 if direction == "LONG" else (entry - exit_price) / entry * 100
    return trade_result(
        entry,
        exit_price,
        entry_time,
        exit_time,
        pnl_pct,
        "TIMEOUT",
        "TIMEOUT_WIN" if pnl_pct > 0 else "TIMEOUT_LOSS" if pnl_pct < 0 else "TIMEOUT_FLAT",
        len(candles),
        max_favorable_pct,
        max_adverse_pct,
        breakeven_activated,
        breakeven_time,
        peak,
        trough,
    )


def add_balances(rows: list[dict[str, Any]], start_balance: float = START_BALANCE) -> list[dict[str, Any]]:
    enriched: list[dict[str, Any]] = []
    balance = start_balance
    for row in sorted(rows, key=lambda item: (int(item["entry_time_ms"]), int(float(item["rank"])) if str(item.get("rank", "")).strip() else 10**9)):
        copy = dict(row)
        balance *= 1 + float(copy["pnl_pct"]) / 100
        copy["balance_after"] = balance
        enriched.append(copy)
    return enriched


def select_non_overlapping(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    selected: list[dict[str, Any]] = []
    busy_until = -1
    for row in sorted(rows, key=lambda item: (int(item["entry_time_ms"]), int(float(item["rank"])) if str(item.get("rank", "")).strip() else 10**9)):
        entry = int(row["entry_time_ms"])
        if entry >= busy_until:
            selected.append(dict(row))
            busy_until = int(row["exit_time_ms"])
    return selected


def summarize(rows: list[dict[str, Any]], scenario: str, sample_type: str, threshold: float) -> dict[str, Any]:
    total = len(rows)
    pnls = [float(row["pnl_pct"]) for row in rows]
    wins = sum(1 for row in rows if row["outcome"] == "WIN")
    losses = sum(1 for row in rows if row["outcome"] == "LOSS")
    timeouts = sum(1 for row in rows if row["outcome"] == "TIMEOUT")
    breakevens = sum(1 for row in rows if row["exit_reason"] == "BREAKEVEN_SL")
    positives = sum(pnl for pnl in pnls if pnl > 0)
    negatives = abs(sum(pnl for pnl in pnls if pnl < 0))
    final_balance = float(rows[-1]["balance_after"]) if rows else START_BALANCE

    peak_balance = START_BALANCE
    max_drawdown = 0.0
    for row in rows:
        balance = float(row["balance_after"])
        peak_balance = max(peak_balance, balance)
        if peak_balance:
            max_drawdown = min(max_drawdown, (balance / peak_balance - 1) * 100)

    return {
        "scenario": scenario,
        "sample_type": sample_type,
        "breakeven_trigger_pct": threshold * 100,
        "trades": total,
        "wins": wins,
        "losses": losses,
        "timeouts": timeouts,
        "breakeven_exits": breakevens,
        "long_trades": sum(1 for row in rows if row["direction"] == "LONG"),
        "short_trades": sum(1 for row in rows if row["direction"] == "SHORT"),
        "win_rate_pct": wins / total * 100 if total else 0.0,
        "avg_pnl_pct": sum(pnls) / total if total else 0.0,
        "median_pnl_pct": statistics.median(pnls) if pnls else 0.0,
        "sum_pnl_pct": sum(pnls),
        "profit_factor": positives / negatives if negatives else "",
        "final_balance": final_balance,
        "total_return_pct": (final_balance / START_BALANCE - 1) * 100,
        "max_drawdown_pct": max_drawdown,
        "avg_max_favorable_pct": sum(float(row["max_favorable_pct"]) for row in rows) / total if total else 0.0,
        "avg_max_adverse_pct": sum(float(row["max_adverse_pct"]) for row in rows) / total if total else 0.0,
        "first_entry_utc": rows[0]["entry_time_utc"] if rows else "",
        "last_exit_utc": max((row["exit_time_utc"] for row in rows), default=""),
    }


def summarize_by_event_type(rows_by_key: dict[tuple[str, str, float], list[dict[str, Any]]]) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    for (scenario, sample_type, threshold), rows in rows_by_key.items():
        buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in rows:
            buckets[str(row.get("event_type", "") or "UNKNOWN")].append(row)
        for event_type, type_rows in sorted(buckets.items()):
            item = summarize(type_rows, scenario, sample_type, threshold)
            item["event_type"] = event_type
            output.append(item)
    return output


def write_sheet(workbook: xlsxwriter.Workbook, name: str, rows: list[dict[str, Any]], columns: list[str]) -> None:
    worksheet = workbook.add_worksheet(name[:31])
    header_fmt = workbook.add_format({"bold": True, "bg_color": "#D9EAF7", "border": 1})
    money_fmt = workbook.add_format({"num_format": "0.00"})
    pct_fmt = workbook.add_format({"num_format": "0.000"})
    wrap_fmt = workbook.add_format({"text_wrap": True, "valign": "top"})
    url_fmt = workbook.add_format({"font_color": "blue", "underline": 1})

    for col_idx, column in enumerate(columns):
        worksheet.write(0, col_idx, column, header_fmt)
    for row_idx, row in enumerate(rows, start=1):
        for col_idx, column in enumerate(columns):
            value = row.get(column, "")
            if column == "source_url" and value:
                text = str(value)
                if text.startswith("http"):
                    worksheet.write_url(row_idx, col_idx, text, url_fmt, string=text[:255])
                else:
                    worksheet.write(row_idx, col_idx, text)
            elif isinstance(value, bool):
                worksheet.write_boolean(row_idx, col_idx, value)
            elif isinstance(value, (int, float)) and not isinstance(value, bool):
                worksheet.write_number(row_idx, col_idx, round_num(value, 8), pct_fmt if "pct" in column or column.endswith("_minutes") else money_fmt)
            else:
                fmt = wrap_fmt if column in {"event", "source_url"} else None
                worksheet.write(row_idx, col_idx, value, fmt)

    worksheet.freeze_panes(1, 0)
    if rows:
        worksheet.autofilter(0, 0, len(rows), max(len(columns) - 1, 0))
    for col_idx, column in enumerate(columns):
        width = 14
        if column in {"event", "source_url"}:
            width = 55
        elif column in {"source", "event_type", "exit_reason"}:
            width = 22
        elif column.endswith("_utc"):
            width = 21
        worksheet.set_column(col_idx, col_idx, width)


def write_methodology_sheet(
    workbook: xlsxwriter.Workbook,
    input_path: Path,
    linked_events: int,
    skipped_events: int,
    requests_used: int,
    args: argparse.Namespace,
) -> None:
    worksheet = workbook.add_worksheet("methodology")
    bold = workbook.add_format({"bold": True})
    wrap = workbook.add_format({"text_wrap": True, "valign": "top"})
    rows = [
        ("input_file", str(input_path)),
        ("linked_events_tested", linked_events),
        ("skipped_rows", skipped_events),
        ("symbol", args.symbol),
        ("candle_interval", args.interval),
        ("horizon_hours", args.timeout_hours),
        ("fixed_stop_loss_pct", args.sl_pct * 100),
        ("trailing_stop_pct", args.trailing_pct * 100),
        ("breakeven_scenarios_pct", ", ".join(str(value * 100) for value in args.breakeven_triggers)),
        ("binance_requests_used", requests_used),
        ("entry_rule", "First 15m Binance candle open at or after news_time_utc."),
        ("signal_rule", "The row signal is treated as an oracle proxy for an LLM news decision: BULLISH/LONG -> long, SHORT/BEARISH -> short."),
        ("portfolio_rule", "independent_all_trades keeps every linked event as a separate observation; single_position_portfolio skips entries that occur before the previous selected trade exits."),
        ("limits", "No fees, no slippage, no latency beyond next 15m candle. This tests the value of linked news timing plus an assumed correct directional classification; it is not yet a live LLM classifier backtest."),
    ]
    for row_idx, (key, value) in enumerate(rows):
        worksheet.write(row_idx, 0, key, bold)
        worksheet.write(row_idx, 1, value, wrap)
    worksheet.set_column(0, 0, 28)
    worksheet.set_column(1, 1, 120)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", default=str(runtime_file("btc_events_variant_2_recommended_multihorizon_enriched_sources.xlsx")))
    parser.add_argument("--output", default=str(runtime_file("btc_news_event_12h_oracle_llm_backtest.xlsx")))
    parser.add_argument("--cache-json", default=str(runtime_file("btc_news_event_12h_candle_cache.json")))
    parser.add_argument("--symbol", default="BTCUSDT")
    parser.add_argument("--interval", default="15m", choices=sorted(INTERVAL_MS))
    parser.add_argument("--timeout-hours", type=float, default=12.0)
    parser.add_argument("--sl-pct", type=float, default=0.007)
    parser.add_argument("--trailing-pct", type=float, default=0.015)
    parser.add_argument("--breakeven-triggers", type=float, nargs="+", default=[0.005, 0.008, 0.010])
    parser.add_argument("--sleep", type=float, default=0.05)
    args = parser.parse_args()

    input_path = Path(args.input)
    output_path = Path(args.output)
    cache_path = Path(args.cache_json)

    rows = read_xlsx_first_sheet(input_path)
    events, skipped = prepare_linked_events(rows)
    if not events:
        raise RuntimeError("No linked events with source_url/news_time_utc/signal were found.")

    candle_cache: dict[str, list[dict[str, Any]]] = {}
    if cache_path.exists():
        candle_cache = json.loads(cache_path.read_text(encoding="utf-8"))

    requests_used = 0
    interval_ms = INTERVAL_MS[args.interval]
    horizon_ms = int(args.timeout_hours * 60 * 60 * 1000)
    event_candles: dict[str, list[dict[str, Any]]] = {}

    for index, event in enumerate(events, start=1):
        entry_start = ceil_to_interval_ms(event["_news_dt"], interval_ms)
        end_ms = entry_start + horizon_ms
        cache_key = f"{args.symbol}:{args.interval}:{entry_start}:{end_ms}"
        if cache_key not in candle_cache:
            raw, request_count = fetch_klines(args.symbol, args.interval, entry_start, end_ms, args.sleep)
            requests_used += request_count
            candle_cache[cache_key] = [candle_to_dict(item) for item in raw]
            cache_path.write_text(json.dumps(candle_cache, ensure_ascii=False), encoding="utf-8")
        candles = [dict(item) for item in candle_cache[cache_key]]
        if not candles:
            skipped.append({"rank": event.get("rank", ""), "reason": "no_binance_candles", "news_time_utc": event.get("news_time_utc", "")})
            continue
        event_candles[str(event["rank"])] = candles
        print(f"candles {index:03d}/{len(events)} rank={event['rank']} {event['news_time_utc']} bars={len(candles)}", flush=True)

    all_summary_rows: list[dict[str, Any]] = []
    rows_by_key: dict[tuple[str, str, float], list[dict[str, Any]]] = {}
    workbook = xlsxwriter.Workbook(str(output_path))

    for threshold in args.breakeven_triggers:
        scenario = f"breakeven_{threshold * 100:.1f}pct".replace(".", "p")
        raw_trades: list[dict[str, Any]] = []
        for event in events:
            rank_key = str(event["rank"])
            candles = event_candles.get(rank_key, [])
            if not candles:
                continue
            trade = simulate_trade_breakeven(candles, event["direction"], args.sl_pct, args.trailing_pct, threshold)
            clean_event = {key: value for key, value in event.items() if not key.startswith("_")}
            raw_trades.append(
                {
                    "scenario": scenario,
                    "breakeven_trigger_pct": threshold * 100,
                    **clean_event,
                    **trade,
                }
            )

        independent = add_balances([{**row, "sample_type": "independent_all_trades"} for row in raw_trades])
        portfolio = add_balances([{**row, "sample_type": "single_position_portfolio"} for row in select_non_overlapping(raw_trades)])

        rows_by_key[(scenario, "independent_all_trades", threshold)] = independent
        rows_by_key[(scenario, "single_position_portfolio", threshold)] = portfolio
        all_summary_rows.append(summarize(independent, scenario, "independent_all_trades", threshold))
        all_summary_rows.append(summarize(portfolio, scenario, "single_position_portfolio", threshold))

        sheet_suffix = f"{threshold * 100:.1f}".replace(".", "p")
        write_sheet(workbook, f"trades_all_be_{sheet_suffix}", independent, TRADE_COLUMNS)
        write_sheet(workbook, f"portfolio_be_{sheet_suffix}", portfolio, TRADE_COLUMNS)

    by_type_columns = ["event_type", *SUMMARY_COLUMNS]
    write_sheet(workbook, "summary", all_summary_rows, SUMMARY_COLUMNS)
    write_sheet(workbook, "by_event_type", summarize_by_event_type(rows_by_key), by_type_columns)
    write_sheet(workbook, "skipped_rows", skipped, sorted({key for row in skipped for key in row.keys()}))
    write_methodology_sheet(workbook, input_path, len(events), len(skipped), requests_used, args)
    workbook.close()

    summary_path = output_path.with_suffix(".summary.json")
    summary_path.write_text(json.dumps(all_summary_rows, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {output_path}", flush=True)
    print(f"wrote {summary_path}", flush=True)


if __name__ == "__main__":
    main()
