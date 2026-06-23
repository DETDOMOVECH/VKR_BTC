"""Backtest active LLM strategy signals from the pipeline DB."""

from __future__ import annotations

import argparse
import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import xlsxwriter

from btc_news_event_12h_backtest import candle_to_dict, fetch_klines, parse_utc
from news_pipeline_storage import DEFAULT_DB_PATH, connect, utc_now
from btc_news_event_risk_experiment import simulate_managed
from project_paths import runtime_file


DEFAULT_OUTPUT = str(runtime_file("btc_news_pipeline_signal_backtest.xlsx"))
DEFAULT_CACHE = str(runtime_file("btc_news_pipeline_signal_backtest_candles.json"))


def dt_to_ms(dt: datetime) -> int:
    return int(dt.astimezone(timezone.utc).timestamp() * 1000)


def iso_ms(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_cache(path: Path) -> dict[str, list[dict[str, Any]]]:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {}


def save_cache(path: Path, cache: dict[str, list[dict[str, Any]]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")


def active_signals(conn) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT
            ss.id AS strategy_signal_id,
            ss.candidate_event_id,
            ss.strategy_id,
            ss.direction,
            ss.planned_entry_time_utc,
            ss.status,
            ss.llm_confidence,
            sc.sl_pct,
            sc.trailing_pct,
            sc.breakeven_trigger_pct,
            sc.max_hold_hours,
            ce.event_title,
            ce.event_time_utc,
            ce.status AS candidate_status,
            nn.source_name,
            nn.canonical_url
        FROM strategy_signals ss
        JOIN strategy_configs sc ON sc.strategy_id = ss.strategy_id
        JOIN candidate_events ce ON ce.id = ss.candidate_event_id
        JOIN normalized_news nn ON nn.id = ce.normalized_news_id
        WHERE ss.status = 'paper_pending'
          AND ce.status = 'accepted_quality'
        ORDER BY ss.planned_entry_time_utc
        """
    ).fetchall()
    return [dict(row) for row in rows]


def fetch_signal_candles(
    signal: dict[str, Any],
    cache: dict[str, list[dict[str, Any]]],
    interval: str,
    sleep: float,
) -> tuple[list[dict[str, Any]], bool]:
    entry_dt = parse_utc(signal["planned_entry_time_utc"])
    now_dt = datetime.now(timezone.utc)
    horizon_dt = entry_dt + timedelta(hours=float(signal["max_hold_hours"]))
    end_dt = min(now_dt, horizon_dt)
    complete = now_dt >= horizon_dt
    start_ms = dt_to_ms(entry_dt)
    end_ms = dt_to_ms(end_dt)
    if end_ms <= start_ms:
        return [], False
    cache_key = f"BTCUSDT:{interval}:{start_ms}:{end_ms}"
    if cache_key not in cache:
        raw, _ = fetch_klines("BTCUSDT", interval, start_ms, end_ms, sleep)
        cache[cache_key] = [candle_to_dict(item) for item in raw]
    return [dict(item) for item in cache[cache_key]], complete


def round_num(value: Any, digits: int = 8) -> Any:
    try:
        as_float = float(value)
    except (TypeError, ValueError):
        return value
    if math.isnan(as_float) or math.isinf(as_float):
        return ""
    return round(as_float, digits)


def upsert_paper_trade(conn, signal: dict[str, Any], result: dict[str, Any], status: str) -> None:
    now = utc_now()
    conn.execute(
        """
        INSERT INTO paper_trades (
            strategy_signal_id, strategy_id, direction, entry_time_utc, entry_price,
            exit_time_utc, exit_price, pnl_pct, exit_reason, status,
            max_favorable_pct, max_adverse_pct, created_at_utc, updated_at_utc
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(strategy_signal_id) DO UPDATE SET
            entry_time_utc = excluded.entry_time_utc,
            entry_price = excluded.entry_price,
            exit_time_utc = excluded.exit_time_utc,
            exit_price = excluded.exit_price,
            pnl_pct = excluded.pnl_pct,
            exit_reason = excluded.exit_reason,
            status = excluded.status,
            max_favorable_pct = excluded.max_favorable_pct,
            max_adverse_pct = excluded.max_adverse_pct,
            updated_at_utc = excluded.updated_at_utc
        """,
        (
            signal["strategy_signal_id"],
            signal["strategy_id"],
            signal["direction"],
            result.get("entry_time_utc", ""),
            result.get("entry_price"),
            result.get("exit_time_utc", ""),
            result.get("exit_price"),
            result.get("pnl_pct"),
            result.get("exit_reason", ""),
            status,
            result.get("max_favorable_pct"),
            result.get("max_adverse_pct"),
            now,
            now,
        ),
    )
    if status.startswith("closed"):
        conn.execute(
            "UPDATE strategy_signals SET status = 'paper_closed', updated_at_utc = ? WHERE id = ?",
            (now, signal["strategy_signal_id"]),
        )
    conn.commit()


def write_report(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook = xlsxwriter.Workbook(str(path))
    worksheet = workbook.add_worksheet("signal_backtest")
    header_fmt = workbook.add_format({"bold": True, "bg_color": "#D9EAF7", "border": 1})
    wrap_fmt = workbook.add_format({"text_wrap": True, "valign": "top"})
    columns = [
        "strategy_signal_id",
        "candidate_event_id",
        "status",
        "event_title",
        "source_name",
        "canonical_url",
        "strategy_id",
        "direction",
        "llm_confidence",
        "planned_entry_time_utc",
        "entry_time_utc",
        "exit_time_utc",
        "entry_price",
        "exit_price",
        "pnl_pct",
        "exit_reason",
        "bars_used",
        "hold_hours",
        "max_favorable_pct",
        "max_adverse_pct",
        "candles",
        "window_complete",
    ]
    for col_idx, column in enumerate(columns):
        worksheet.write(0, col_idx, column, header_fmt)
    for row_idx, row in enumerate(rows, start=1):
        for col_idx, column in enumerate(columns):
            value = row.get(column, "")
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                worksheet.write_number(row_idx, col_idx, float(round_num(value)))
            else:
                worksheet.write(row_idx, col_idx, value, wrap_fmt if column in {"event_title", "canonical_url"} else None)
    worksheet.freeze_panes(1, 0)
    worksheet.autofilter(0, 0, max(1, len(rows)), len(columns) - 1)
    for idx, column in enumerate(columns):
        width = 16
        if column in {"event_title", "canonical_url"}:
            width = 58
        elif column.endswith("_utc"):
            width = 22
        elif column in {"strategy_id", "source_name", "exit_reason"}:
            width = 30
        worksheet.set_column(idx, idx, width)
    workbook.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=DEFAULT_DB_PATH)
    parser.add_argument("--output", default=DEFAULT_OUTPUT)
    parser.add_argument("--cache-json", default=DEFAULT_CACHE)
    parser.add_argument("--interval", default="1m")
    parser.add_argument("--sleep", type=float, default=0.05)
    args = parser.parse_args()

    cache_path = Path(args.cache_json)
    cache = load_cache(cache_path)
    output_rows: list[dict[str, Any]] = []
    with connect(args.db) as conn:
        signals = active_signals(conn)
        for signal in signals:
            candles, complete = fetch_signal_candles(signal, cache, args.interval, args.sleep)
            if not candles:
                output_rows.append({**signal, "status": "no_candles", "candles": 0, "window_complete": complete})
                continue
            result = simulate_managed(
                candles,
                signal["direction"],
                float(signal["sl_pct"]) / 100,
                float(signal["trailing_pct"]) / 100,
                float(signal["breakeven_trigger_pct"]) / 100,
                entry_delay_bars=0,
                stop_warmup_bars=0,
            )
            exit_reason = str(result.get("exit_reason", ""))
            closed_by_rule = exit_reason in {"SL", "TRAILING_TP", "BREAKEVEN_SL"}
            status = "closed_backtest" if complete or closed_by_rule else "open_partial_backtest"
            if status == "open_partial_backtest" and exit_reason.startswith("TIMEOUT"):
                pnl = float(result.get("pnl_pct", 0) or 0)
                result["exit_reason"] = "MARK_TO_MARKET_WIN" if pnl > 0 else "MARK_TO_MARKET_LOSS" if pnl < 0 else "MARK_TO_MARKET_FLAT"
            upsert_paper_trade(conn, signal, result, status)
            output_rows.append(
                {
                    **signal,
                    **result,
                    "status": status,
                    "candles": len(candles),
                    "window_complete": int(complete),
                }
            )
    save_cache(cache_path, cache)
    write_report(Path(args.output), output_rows)
    print(json.dumps({"signals_tested": len(output_rows), "output": args.output, "rows": output_rows}, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
