"""Build three BTC event-detection variants with compact 12-hour price columns."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

import pandas as pd


from btc_news_event_12h_backtest import candle_to_dict, fetch_klines, iso_ms, parse_utc, round_num  # noqa: E402
from btc_combined_volatility_events import (  # noqa: E402
    Candidate,
    build_directional_change,
    build_window_detector,
    cluster_candidates,
)
from btc_volatility_news_linker import MANUAL_LINKS, parse_utc as parse_link_utc  # noqa: E402


HOUR_MS = 60 * 60 * 1000
PRICE_COLUMNS = [f"price_{hour}h" for hour in range(1, 13)]
CHANGE_COLUMNS = [f"change_{hour}h_pct" for hour in range(1, 13)]

OUTPUT_COLUMNS = [
    "rank",
    "event_time_utc",
    "signal",
    "move_pct",
    "entry_price",
    *PRICE_COLUMNS,
    *CHANGE_COLUMNS,
    "event",
    "event_type",
    "source",
    "source_type",
    "news_time_utc",
    "source_url",
]


def manual_link_for_time(event_time_utc: str) -> dict[str, str] | None:
    link = MANUAL_LINKS.get(event_time_utc)
    if link:
        return link
    event_dt = parse_link_utc(event_time_utc)
    best_key = ""
    best_delta = 6 * 60 * 60 + 1
    for key in MANUAL_LINKS:
        if key[:10] != event_time_utc[:10]:
            continue
        delta = abs((parse_link_utc(key) - event_dt).total_seconds())
        if delta < best_delta:
            best_delta = delta
            best_key = key
    if best_key and best_delta <= 6 * 60 * 60:
        return MANUAL_LINKS[best_key]
    return None


def compact_row(rank: int, cluster: Any, candles: list[dict[str, Any]]) -> dict[str, Any]:
    best = cluster.best
    start_idx = cluster.start_idx
    entry_time = iso_ms(cluster.start_ms)
    entry_price = float(candles[start_idx]["open"])
    row: dict[str, Any] = {
        "rank": rank,
        "event_time_utc": entry_time,
        "signal": cluster.signal,
        "move_pct": round_num(best.max_abs_move_pct, 6),
        "entry_price": round_num(entry_price, 2),
    }
    for hour in range(1, 13):
        idx = start_idx + hour
        if idx < len(candles):
            price = float(candles[idx]["open"])
            row[f"price_{hour}h"] = round_num(price, 2)
            row[f"change_{hour}h_pct"] = round_num((price / entry_price - 1.0) * 100.0, 6)
        else:
            row[f"price_{hour}h"] = ""
            row[f"change_{hour}h_pct"] = ""

    link = manual_link_for_time(entry_time)
    if link:
        row.update(
            {
                "event": link["event"],
                "event_type": link["event_type"],
                "source": link["source"],
                "source_type": link["source_type"],
                "news_time_utc": link["news_time_utc"],
                "source_url": link["source_url"],
            }
        )
    else:
        row.update(
            {
                "event": "UNKNOWN",
                "event_type": "UNKNOWN",
                "source": "UNKNOWN",
                "source_type": "UNKNOWN",
                "news_time_utc": "",
                "source_url": "",
            }
        )
    return row


def clusters_to_rows(clusters: list[Any], candles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ranked = sorted(clusters, key=lambda cluster: (-cluster.best.max_abs_move_pct, cluster.start_ms))
    return [compact_row(rank, cluster, candles) for rank, cluster in enumerate(ranked, start=1)]


def current_combined(candles: list[dict[str, Any]], threshold_pct: float, gap_hours: float) -> tuple[list[Any], dict[str, int]]:
    detectors = {
        "2h_extreme": build_window_detector("2h_extreme", candles, 2, threshold_pct, "extreme"),
        "6h_close": build_window_detector("6h_close", candles, 6, threshold_pct, "close"),
        "directional_change": build_directional_change(candles, threshold_pct),
    }
    candidates = [candidate for values in detectors.values() for candidate in values]
    return cluster_candidates(candidates, gap_hours), {key: len(value) for key, value in detectors.items()}


def recommended_multihorizon(candles: list[dict[str, Any]], threshold_pct: float, gap_hours: float) -> tuple[list[Any], dict[str, int]]:
    detectors = {
        "1h_extreme": build_window_detector("1h_extreme", candles, 1, threshold_pct, "extreme"),
        "2h_extreme": build_window_detector("2h_extreme", candles, 2, threshold_pct, "extreme"),
        "4h_close": build_window_detector("4h_close", candles, 4, threshold_pct, "close"),
        "6h_close": build_window_detector("6h_close", candles, 6, threshold_pct, "close"),
        "12h_close": build_window_detector("12h_close", candles, 12, threshold_pct, "close"),
        "directional_change": build_directional_change(candles, threshold_pct),
    }
    candidates = [candidate for values in detectors.values() for candidate in values]
    return cluster_candidates(candidates, gap_hours), {key: len(value) for key, value in detectors.items()}


def qwen_adaptive(candles: list[dict[str, Any]], threshold_pct: float, gap_hours: float, k_sigma: float) -> tuple[list[Any], dict[str, int]]:
    horizons = [1, 4, 24]
    closes = [float(c["close"]) for c in candles]
    log_prices = [math.log(price) for price in closes]
    detectors: dict[str, list[Candidate]] = {}

    for tau in horizons:
        name = f"qwen_logret_{tau}h"
        candidates: list[Candidate] = []
        returns: list[float | None] = [None] * len(candles)
        for idx in range(tau, len(candles)):
            returns[idx] = log_prices[idx] - log_prices[idx - tau]

        stat_window = max(20, 20 * tau)
        for idx in range(tau + stat_window, len(candles)):
            hist = [value for value in returns[idx - stat_window : idx] if value is not None]
            if len(hist) < max(10, stat_window // 2):
                continue
            mu = sum(hist) / len(hist)
            var = sum((value - mu) ** 2 for value in hist) / max(1, len(hist) - 1)
            std = math.sqrt(var)
            threshold = max(math.log1p(threshold_pct / 100.0), abs(mu) + k_sigma * std)
            observed = returns[idx]
            if observed is None or abs(observed) <= threshold:
                continue
            start_idx = idx - tau
            move_pct = (math.exp(observed) - 1.0) * 100.0
            signal = "BULLISH" if move_pct >= 0 else "SHORT"
            window = candles[start_idx : idx + 1]
            candidates.append(
                Candidate(
                    detector=name,
                    signal=signal,
                    start_idx=start_idx,
                    end_idx=idx,
                    start_ms=int(candles[start_idx]["open_time"]),
                    end_ms=int(candles[idx]["open_time"]) + HOUR_MS,
                    entry_price=float(candles[start_idx]["close"]),
                    window_high=max(float(c["high"]) for c in window),
                    window_low=min(float(c["low"]) for c in window),
                    window_close=float(candles[idx]["close"]),
                    up_move_pct=move_pct if move_pct > 0 else 0.0,
                    down_move_pct=move_pct if move_pct < 0 else 0.0,
                    max_abs_move_pct=abs(move_pct),
                )
            )
        detectors[name] = candidates

    all_candidates = [candidate for values in detectors.values() for candidate in values]
    return cluster_candidates(all_candidates, gap_hours), {key: len(value) for key, value in detectors.items()}


def write_xlsx(path: Path, rows: list[dict[str, Any]]) -> None:
    df = pd.DataFrame(rows, columns=OUTPUT_COLUMNS)
    with pd.ExcelWriter(path, engine="xlsxwriter") as writer:
        df.to_excel(writer, sheet_name="events", index=False)
        workbook = writer.book
        worksheet = writer.sheets["events"]
        price_format = workbook.add_format({"num_format": "0.00"})
        pct_format = workbook.add_format({"num_format": "0.000000"})
        rank_format = workbook.add_format({"num_format": "0"})
        worksheet.freeze_panes(1, 0)
        if not df.empty:
            worksheet.autofilter(0, 0, len(df), len(df.columns) - 1)
        for idx, column in enumerate(df.columns):
            fmt = None
            if column == "rank":
                fmt = rank_format
            elif column == "move_pct" or column in CHANGE_COLUMNS:
                fmt = pct_format
            elif column == "entry_price" or column in PRICE_COLUMNS:
                fmt = price_format
            worksheet.set_column(idx, idx, max(11, min(48, len(str(column)) + 2)), fmt)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build three BTC volatility event variants.")
    parser.add_argument("--symbol", default="BTCUSDT")
    parser.add_argument("--start", default="2021-01-01T00:00:00Z")
    parser.add_argument("--end", default="2026-05-01T00:00:00Z")
    parser.add_argument("--threshold-pct", type=float, default=4.0)
    parser.add_argument("--cluster-gap-hours", type=float, default=2.0)
    parser.add_argument("--k-sigma", type=float, default=2.5)
    parser.add_argument("--sleep", type=float, default=0.1)
    parser.add_argument("--output-dir", type=Path, default=Path("."))
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    start_ms = int(parse_utc(args.start).timestamp() * 1000)
    end_ms = int(parse_utc(args.end).timestamp() * 1000)
    raw, requests_used = fetch_klines(args.symbol, "1h", start_ms, end_ms, args.sleep)
    candles = [candle_to_dict(kline) for kline in raw]

    variants = [
        ("variant_1_current_combined", current_combined),
        ("variant_2_recommended_multihorizon", recommended_multihorizon),
        ("variant_3_qwen_adaptive", lambda c, t, g: qwen_adaptive(c, t, g, args.k_sigma)),
    ]
    summary: dict[str, Any] = {
        "symbol": args.symbol,
        "start_utc": args.start,
        "end_utc": args.end,
        "threshold_pct": args.threshold_pct,
        "cluster_gap_hours": args.cluster_gap_hours,
        "candles_downloaded": len(candles),
        "binance_requests": requests_used,
        "variants": {},
    }

    for name, builder in variants:
        clusters, detector_counts = builder(candles, args.threshold_pct, args.cluster_gap_hours)
        rows = clusters_to_rows(clusters, candles)
        path = args.output_dir / f"btc_events_{name}.xlsx"
        write_xlsx(path, rows)
        summary["variants"][name] = {
            "detector_counts": detector_counts,
            "events": len(rows),
            "known_sources": sum(1 for row in rows if row.get("event") != "UNKNOWN"),
            "unknown": sum(1 for row in rows if row.get("event") == "UNKNOWN"),
            "output": str(path),
        }

    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
