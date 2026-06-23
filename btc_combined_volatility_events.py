"""Build a high-recall BTC volatility-event dataset from several detectors.

Detectors:
  - 2h_extreme: catches sharp intrawindow high/low spikes;
  - 6h_close: catches stretched directional close-to-close moves;
  - directional_change: catches 4% reversals from local extrema.

The output CSV is intentionally compatible with btc_volatility_news_linker.py.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


from btc_news_event_12h_backtest import (
    INTERVAL_MS,
    candle_to_dict,
    fetch_klines,
    iso_ms,
    parse_utc,
    round_num,
)


HOUR_MS = 60 * 60 * 1000

BASE_OUTPUT_COLUMNS = [
    "volatility_rank_id",
    "event_cluster_id",
    "symbol",
    "timeframe",
    "entry_time_utc",
    "entry_price",
    "window_start_utc",
    "window_end_utc",
    "detection_methods",
    "window_high",
    "window_low",
    "window_close",
    "up_move_pct",
    "down_move_pct",
    "max_abs_move_pct",
    "binary_signal",
    "price_4h_time_utc",
    "price_4h",
    "price_12h_time_utc",
    "price_12h",
    "event_title",
    "event_type",
    "event_summary",
    "source_type",
    "source_name",
    "source_url",
    "source_published_utc",
    "source_is_primary",
    "source_time_confidence",
    "match_confidence",
    "requires_local_login",
    "extended_news_window",
    "notes",
]


def candle_output_columns() -> list[str]:
    columns: list[str] = []
    for hour in range(1, 13):
        prefix = f"c{hour:02d}"
        columns.extend(
            [
                f"{prefix}_time_utc",
                f"{prefix}_open",
                f"{prefix}_high",
                f"{prefix}_low",
                f"{prefix}_close",
                f"{prefix}_close_change_pct",
            ]
        )
    return columns


OUTPUT_COLUMNS = BASE_OUTPUT_COLUMNS[:21] + candle_output_columns() + BASE_OUTPUT_COLUMNS[21:]


@dataclass
class Candidate:
    detector: str
    signal: str
    start_idx: int
    end_idx: int
    start_ms: int
    end_ms: int
    entry_price: float
    window_high: float
    window_low: float
    window_close: float
    up_move_pct: float
    down_move_pct: float
    max_abs_move_pct: float


@dataclass
class Cluster:
    signal: str
    candidates: list[Candidate] = field(default_factory=list)
    start_idx: int = 0
    end_idx: int = 0
    start_ms: int = 0
    end_ms: int = 0

    def add(self, candidate: Candidate) -> None:
        if not self.candidates:
            self.signal = candidate.signal
            self.start_idx = candidate.start_idx
            self.end_idx = candidate.end_idx
            self.start_ms = candidate.start_ms
            self.end_ms = candidate.end_ms
        else:
            self.start_idx = min(self.start_idx, candidate.start_idx)
            self.end_idx = max(self.end_idx, candidate.end_idx)
            self.start_ms = min(self.start_ms, candidate.start_ms)
            self.end_ms = max(self.end_ms, candidate.end_ms)
        self.candidates.append(candidate)

    @property
    def best(self) -> Candidate:
        return max(self.candidates, key=lambda item: item.max_abs_move_pct)


def checkpoint(candles: list[dict[str, Any]], index: int) -> tuple[str, float | str]:
    if 0 <= index < len(candles):
        candle = candles[index]
        return iso_ms(candle["open_time"]), round_num(candle["open"], 2)
    return "", ""


def signed_parts(move_pct: float) -> tuple[float, float, str]:
    if move_pct >= 0:
        return move_pct, 0.0, "BULLISH"
    return 0.0, move_pct, "SHORT"


def window_candidate(
    detector: str,
    candles: list[dict[str, Any]],
    idx: int,
    window_candles: int,
    threshold_pct: float,
    mode: str,
) -> Candidate | None:
    window = candles[idx : idx + window_candles]
    if len(window) < window_candles:
        return None
    entry_price = window[0]["open"]
    window_high = max(c["high"] for c in window)
    window_low = min(c["low"] for c in window)
    window_close = window[-1]["close"]

    if mode == "extreme":
        up_move_pct = (window_high / entry_price - 1.0) * 100.0
        down_move_pct = (window_low / entry_price - 1.0) * 100.0
        signal = "BULLISH" if abs(up_move_pct) >= abs(down_move_pct) else "SHORT"
        max_abs_move_pct = max(abs(up_move_pct), abs(down_move_pct))
    elif mode == "close":
        net_move_pct = (window_close / entry_price - 1.0) * 100.0
        up_move_pct, down_move_pct, signal = signed_parts(net_move_pct)
        max_abs_move_pct = abs(net_move_pct)
    else:
        raise ValueError(mode)

    if max_abs_move_pct < threshold_pct:
        return None

    return Candidate(
        detector=detector,
        signal=signal,
        start_idx=idx,
        end_idx=idx + window_candles - 1,
        start_ms=int(window[0]["open_time"]),
        end_ms=int(window[0]["open_time"]) + window_candles * HOUR_MS,
        entry_price=entry_price,
        window_high=window_high,
        window_low=window_low,
        window_close=window_close,
        up_move_pct=up_move_pct,
        down_move_pct=down_move_pct,
        max_abs_move_pct=max_abs_move_pct,
    )


def dedup_candidates(candidates: list[Candidate]) -> list[Candidate]:
    ranked = sorted(candidates, key=lambda item: (-item.max_abs_move_pct, item.start_ms))
    selected: list[Candidate] = []
    for candidate in ranked:
        overlaps = any(candidate.start_ms < kept.end_ms and candidate.end_ms > kept.start_ms for kept in selected)
        if not overlaps:
            selected.append(candidate)
    return sorted(selected, key=lambda item: item.start_ms)


def build_window_detector(
    detector: str,
    candles: list[dict[str, Any]],
    window_candles: int,
    threshold_pct: float,
    mode: str,
) -> list[Candidate]:
    candidates = [
        candidate
        for idx in range(0, len(candles) - window_candles + 1)
        if (candidate := window_candidate(detector, candles, idx, window_candles, threshold_pct, mode)) is not None
    ]
    return dedup_candidates(candidates)


def build_directional_change(candles: list[dict[str, Any]], threshold_pct: float) -> list[Candidate]:
    if not candles:
        return []
    theta = threshold_pct / 100.0
    candidates: list[Candidate] = []
    mode = "neutral"
    peak_idx = trough_idx = 0
    peak = trough = candles[0]["close"]

    for idx in range(1, len(candles)):
        price = candles[idx]["close"]
        if mode == "neutral":
            if price > peak:
                peak = price
                peak_idx = idx
            if price < trough:
                trough = price
                trough_idx = idx
            if trough > 0 and price >= trough * (1.0 + theta):
                candidates.append(dc_candidate(candles, trough_idx, idx, "BULLISH"))
                mode = "up"
                peak = price
                peak_idx = idx
            elif peak > 0 and price <= peak * (1.0 - theta):
                candidates.append(dc_candidate(candles, peak_idx, idx, "SHORT"))
                mode = "down"
                trough = price
                trough_idx = idx
        elif mode == "up":
            if price > peak:
                peak = price
                peak_idx = idx
            elif price <= peak * (1.0 - theta):
                candidates.append(dc_candidate(candles, peak_idx, idx, "SHORT"))
                mode = "down"
                trough = price
                trough_idx = idx
        else:
            if price < trough:
                trough = price
                trough_idx = idx
            elif price >= trough * (1.0 + theta):
                candidates.append(dc_candidate(candles, trough_idx, idx, "BULLISH"))
                mode = "up"
                peak = price
                peak_idx = idx

    return candidates


def dc_candidate(candles: list[dict[str, Any]], start_idx: int, end_idx: int, signal: str) -> Candidate:
    start = candles[start_idx]
    end = candles[end_idx]
    entry_price = start["close"]
    window = candles[start_idx : end_idx + 1]
    window_close = end["close"]
    move_pct = (window_close / entry_price - 1.0) * 100.0
    up_move_pct, down_move_pct, _ = signed_parts(move_pct)
    return Candidate(
        detector="directional_change",
        signal=signal,
        start_idx=start_idx,
        end_idx=end_idx,
        start_ms=int(start["open_time"]),
        end_ms=int(end["open_time"]) + HOUR_MS,
        entry_price=entry_price,
        window_high=max(c["high"] for c in window),
        window_low=min(c["low"] for c in window),
        window_close=window_close,
        up_move_pct=up_move_pct,
        down_move_pct=down_move_pct,
        max_abs_move_pct=abs(move_pct),
    )


def cluster_candidates(candidates: list[Candidate], gap_hours: float) -> list[Cluster]:
    ordered = sorted(candidates, key=lambda item: (item.start_ms, item.end_ms))
    clusters: list[Cluster] = []
    for candidate in ordered:
        if not clusters:
            cluster = Cluster(signal=candidate.signal)
            cluster.add(candidate)
            clusters.append(cluster)
            continue
        last = clusters[-1]
        same_direction = candidate.signal == last.signal
        close_enough = candidate.start_ms <= last.end_ms + int(gap_hours * HOUR_MS)
        if same_direction and close_enough:
            last.add(candidate)
        else:
            cluster = Cluster(signal=candidate.signal)
            cluster.add(candidate)
            clusters.append(cluster)
    return clusters


def public_row(cluster: Cluster, rank: int, candles: list[dict[str, Any]], symbol: str) -> dict[str, Any]:
    best = cluster.best
    start_candle = candles[cluster.start_idx]
    window = candles[cluster.start_idx : cluster.end_idx + 1]
    price_4h_time_utc, price_4h = checkpoint(candles, cluster.start_idx + 4)
    price_12h_time_utc, price_12h = checkpoint(candles, cluster.start_idx + 12)
    methods = "|".join(sorted({candidate.detector for candidate in cluster.candidates}))
    row = {
        "volatility_rank_id": rank,
        "event_cluster_id": f"cmb_{rank:05d}",
        "symbol": symbol,
        "timeframe": "1h",
        "entry_time_utc": iso_ms(cluster.start_ms),
        "entry_price": round_num(start_candle["open"], 2),
        "window_start_utc": iso_ms(cluster.start_ms),
        "window_end_utc": iso_ms(cluster.end_ms),
        "detection_methods": methods,
        "window_high": round_num(max(c["high"] for c in window), 2),
        "window_low": round_num(min(c["low"] for c in window), 2),
        "window_close": round_num(window[-1]["close"], 2),
        "up_move_pct": round_num(best.up_move_pct, 6),
        "down_move_pct": round_num(best.down_move_pct, 6),
        "max_abs_move_pct": round_num(best.max_abs_move_pct, 6),
        "binary_signal": cluster.signal,
        "price_4h_time_utc": price_4h_time_utc,
        "price_4h": price_4h,
        "price_12h_time_utc": price_12h_time_utc,
        "price_12h": price_12h,
        "event_title": "",
        "event_type": "UNKNOWN",
        "event_summary": "",
        "source_type": "",
        "source_name": "",
        "source_url": "",
        "source_published_utc": "",
        "source_is_primary": "",
        "source_time_confidence": "",
        "match_confidence": "",
        "requires_local_login": False,
        "extended_news_window": False,
        "notes": "News/source not linked yet",
    }
    row.update(candle_rows(candles, cluster.start_idx, float(start_candle["open"])))
    return row


def candle_rows(candles: list[dict[str, Any]], start_idx: int, entry_price: float) -> dict[str, Any]:
    row: dict[str, Any] = {}
    for offset in range(12):
        prefix = f"c{offset + 1:02d}"
        idx = start_idx + offset
        if 0 <= idx < len(candles):
            candle = candles[idx]
            row[f"{prefix}_time_utc"] = iso_ms(candle["open_time"])
            row[f"{prefix}_open"] = round_num(candle["open"], 2)
            row[f"{prefix}_high"] = round_num(candle["high"], 2)
            row[f"{prefix}_low"] = round_num(candle["low"], 2)
            row[f"{prefix}_close"] = round_num(candle["close"], 2)
            row[f"{prefix}_close_change_pct"] = round_num((candle["close"] / entry_price - 1.0) * 100.0, 6)
        else:
            row[f"{prefix}_time_utc"] = ""
            row[f"{prefix}_open"] = ""
            row[f"{prefix}_high"] = ""
            row[f"{prefix}_low"] = ""
            row[f"{prefix}_close"] = ""
            row[f"{prefix}_close_change_pct"] = ""
    return row


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=OUTPUT_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build combined BTC volatility event candidates.")
    parser.add_argument("--symbol", default="BTCUSDT")
    parser.add_argument("--start", default="2021-01-01T00:00:00Z")
    parser.add_argument("--end", default="2026-05-01T00:00:00Z")
    parser.add_argument("--threshold-pct", type=float, default=4.0)
    parser.add_argument("--cluster-gap-hours", type=float, default=2.0)
    parser.add_argument("--sleep", type=float, default=0.1)
    parser.add_argument("--output", type=Path, default=Path("btc_combined_volatility_events_raw.csv"))
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    start_ms = int(parse_utc(args.start).timestamp() * 1000)
    end_ms = int(parse_utc(args.end).timestamp() * 1000)
    raw, requests_used = fetch_klines(args.symbol, "1h", start_ms, end_ms, args.sleep)
    candles = [candle_to_dict(kline) for kline in raw]

    detector_candidates = {
        "2h_extreme": build_window_detector("2h_extreme", candles, 2, args.threshold_pct, "extreme"),
        "6h_close": build_window_detector("6h_close", candles, 6, args.threshold_pct, "close"),
        "directional_change": build_directional_change(candles, args.threshold_pct),
    }
    all_candidates = [candidate for values in detector_candidates.values() for candidate in values]
    clusters = cluster_candidates(all_candidates, args.cluster_gap_hours)
    clusters = sorted(clusters, key=lambda cluster: (-cluster.best.max_abs_move_pct, cluster.start_ms))
    rows = [public_row(cluster, rank, candles, args.symbol) for rank, cluster in enumerate(clusters, start=1)]
    write_csv(args.output, rows)

    summary = {
        "symbol": args.symbol,
        "start_utc": iso_ms(start_ms),
        "end_utc": iso_ms(end_ms),
        "threshold_pct": args.threshold_pct,
        "cluster_gap_hours": args.cluster_gap_hours,
        "candles_downloaded": len(candles),
        "binance_requests": requests_used,
        "detector_selected_counts": {key: len(value) for key, value in detector_candidates.items()},
        "candidate_total_before_clustering": len(all_candidates),
        "clustered_events": len(rows),
        "output": str(args.output),
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
