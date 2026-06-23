"""Rebuild a BTC impact-event dataset from hourly post-event paths.

The rebuilt dataset uses the observed fade/impact horizon from the top 20
unique linked news events, then keeps every volatility candidate whose absolute
price move reaches the threshold inside that horizon.
"""

from __future__ import annotations

import argparse
from datetime import timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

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


def known_link_mask(df: pd.DataFrame) -> pd.Series:
    source_url = df["source_url"].fillna("").astype(str).str.strip()
    event = df["event"].fillna("").astype(str).str.strip()
    return (
        source_url.ne("")
        & source_url.str.upper().ne("UNKNOWN")
        & event.ne("")
        & event.str.upper().ne("UNKNOWN")
    )


def parse_utc_series(values: pd.Series) -> pd.Series:
    return pd.to_datetime(values, utc=True, errors="coerce")


def add_path_metrics(df: pd.DataFrame, max_hours: int = 12) -> pd.DataFrame:
    result = df.copy()
    for hour in range(1, max_hours + 1):
        change_col = f"change_{hour}h_pct"
        abs_col = f"abs_change_{hour}h_pct"
        dir_col = f"directional_change_{hour}h_pct"
        result[change_col] = pd.to_numeric(result[change_col], errors="coerce")
        result[abs_col] = result[change_col].abs()
        result[dir_col] = np.where(
            result["signal"].fillna("").astype(str).str.upper().eq("SHORT"),
            -result[change_col],
            result[change_col],
        )
    return result


def top20_unique_news(df: pd.DataFrame) -> pd.DataFrame:
    linked = df[known_link_mask(df)].copy()
    linked["news_key"] = (
        linked["source_url"].fillna("").astype(str).str.lower().str.strip()
        + "|"
        + linked["news_time_utc"].fillna("").astype(str).str.strip()
    )
    return linked.sort_values("move_pct", ascending=False).groupby("news_key").head(1).head(20).copy()


def horizon_row(row: pd.Series) -> dict[str, Any]:
    abs_values = np.array([row[f"abs_change_{hour}h_pct"] for hour in range(1, 13)], dtype=float)
    dir_values = np.array([row[f"directional_change_{hour}h_pct"] for hour in range(1, 13)], dtype=float)
    abs_peak_hour = int(np.nanargmax(abs_values) + 1)
    abs_peak_pct = float(np.nanmax(abs_values))
    dir_peak_hour = int(np.nanargmax(dir_values) + 1)
    dir_peak_pct = float(np.nanmax(dir_values))
    hour_abs4 = next((hour for hour, value in enumerate(abs_values, start=1) if value >= 4.0), "")
    hour_80 = next((hour for hour, value in enumerate(abs_values, start=1) if value >= 0.8 * abs_peak_pct), "")
    running_peak = np.maximum.accumulate(abs_values)
    plateau_hour = next(
        (hour for hour, value in enumerate(running_peak, start=1) if abs_peak_pct - value <= 1.0),
        abs_peak_hour,
    )
    return {
        "rank": row.get("rank", ""),
        "event_time_utc": row.get("event_time_utc", ""),
        "signal": row.get("signal", ""),
        "move_pct": row.get("move_pct", ""),
        "abs_peak_hour": abs_peak_hour,
        "abs_peak_pct": abs_peak_pct,
        "directional_peak_hour": dir_peak_hour,
        "directional_peak_pct": dir_peak_pct,
        "hour_abs_change_reaches_4pct": hour_abs4,
        "hour_reaches_80pct_abs_peak": hour_80,
        "plateau_hour_abs_peak_minus_1pct": plateau_hour,
        "event": row.get("event", ""),
        "event_type": row.get("event_type", ""),
        "source": row.get("source", ""),
        "source_type": row.get("source_type", ""),
        "news_time_utc": row.get("news_time_utc", ""),
        "source_url": row.get("source_url", ""),
    }


def choose_impact_horizon(top20: pd.DataFrame) -> tuple[int, pd.DataFrame, dict[str, Any]]:
    calibration = pd.DataFrame([horizon_row(row) for _, row in top20.iterrows()])
    mean_plateau = float(calibration["plateau_hour_abs_peak_minus_1pct"].mean())
    median_plateau = float(calibration["plateau_hour_abs_peak_minus_1pct"].median())
    mean_h80 = float(calibration["hour_reaches_80pct_abs_peak"].replace("", np.nan).mean())
    horizon = int(round(mean_plateau))
    horizon = max(1, min(12, horizon))
    stats = {
        "top20_unique_news": len(calibration),
        "mean_plateau_hour": mean_plateau,
        "median_plateau_hour": median_plateau,
        "mean_hour_reaches_80pct_abs_peak": mean_h80,
        "selected_impact_horizon_hours": horizon,
        "volatility_threshold_abs_pct": 4.0,
    }
    return horizon, calibration, stats


def build_rebuilt_events(df: pd.DataFrame, horizon_hours: int, threshold_pct: float) -> pd.DataFrame:
    result = df.copy()
    change_cols = [f"change_{hour}h_pct" for hour in range(1, horizon_hours + 1)]
    abs_cols = [f"abs_change_{hour}h_pct" for hour in range(1, horizon_hours + 1)]
    result["impact_horizon_hours"] = horizon_hours
    result["threshold_abs_pct"] = threshold_pct
    result["max_abs_change_horizon_pct"] = result[abs_cols].max(axis=1)
    result["impact_peak_hour"] = result[abs_cols].idxmax(axis=1).str.extract(r"(\d+)").astype(float).astype("Int64")
    result["impact_peak_change_pct"] = [
        row[f"change_{int(row['impact_peak_hour'])}h_pct"] if pd.notna(row["impact_peak_hour"]) else np.nan
        for _, row in result.iterrows()
    ]
    result["impact_direction_by_horizon"] = np.where(result["impact_peak_change_pct"] >= 0, "BULLISH", "SHORT")
    result["reaches_threshold_in_horizon"] = result["max_abs_change_horizon_pct"] >= threshold_pct

    event_dt = parse_utc_series(result["event_time_utc"])
    news_dt = parse_utc_series(result["news_time_utc"])
    result["news_delay_minutes"] = (news_dt - event_dt).dt.total_seconds() / 60.0

    source_url = result["source_url"].fillna("").astype(str).str.strip()
    event = result["event"].fillna("").astype(str).str.strip()
    result["has_known_source"] = known_link_mask(result)
    result["source_is_generic"] = source_url.str.lower().isin(GENERIC_SOURCE_URLS)
    result["source_is_post_factum"] = result["news_delay_minutes"] > 0
    result["source_quality"] = np.select(
        [
            ~result["has_known_source"],
            result["source_is_generic"],
            result["source_is_post_factum"],
        ],
        [
            "needs_source_research",
            "generic_source_url",
            "post_factum_source",
        ],
        default="linked_source",
    )
    result["dataset_name"] = "btc_events_rebuilt_impact_h8_abs4"
    keep = result[result["reaches_threshold_in_horizon"]].copy()
    quality_rank = {
        "linked_source": 0,
        "post_factum_source": 1,
        "generic_source_url": 2,
        "needs_source_research": 3,
    }
    keep["_source_quality_rank"] = keep["source_quality"].map(quality_rank).fillna(9)
    keep = (
        keep.sort_values(
            ["event_time_utc", "_source_quality_rank", "max_abs_change_horizon_pct", "move_pct"],
            ascending=[True, True, False, False],
        )
        .drop_duplicates("event_time_utc", keep="first")
        .drop(columns=["_source_quality_rank"])
    )
    keep = keep.sort_values(["max_abs_change_horizon_pct", "event_time_utc"], ascending=[False, True])
    keep.insert(0, "rebuilt_rank", range(1, len(keep) + 1))
    ordered = [
        "rebuilt_rank",
        "dataset_name",
        "rank",
        "event_time_utc",
        "news_time_utc",
        "news_delay_minutes",
        "signal",
        "impact_direction_by_horizon",
        "impact_horizon_hours",
        "threshold_abs_pct",
        "move_pct",
        "max_abs_change_horizon_pct",
        "impact_peak_hour",
        "impact_peak_change_pct",
        "entry_price",
        "event",
        "event_type",
        "source",
        "source_type",
        "source_url",
        "source_quality",
        "has_known_source",
        "source_is_generic",
        "source_is_post_factum",
        *change_cols,
    ]
    return keep[ordered]


def source_coverage(rebuilt: pd.DataFrame, all_rows: pd.DataFrame, horizon_hours: int, threshold_pct: float) -> pd.DataFrame:
    rows = [
        {"metric": "input_rows", "value": len(all_rows)},
        {"metric": "rebuilt_rows", "value": len(rebuilt)},
        {"metric": "impact_horizon_hours", "value": horizon_hours},
        {"metric": "threshold_abs_pct", "value": threshold_pct},
    ]
    for key, value in rebuilt["source_quality"].value_counts(dropna=False).items():
        rows.append({"metric": f"source_quality:{key}", "value": int(value)})
    for key, value in rebuilt["event_type"].fillna("UNKNOWN").replace("", "UNKNOWN").value_counts().items():
        rows.append({"metric": f"event_type:{key}", "value": int(value)})
    return pd.DataFrame(rows)


def write_workbook(
    output_path: Path,
    rebuilt: pd.DataFrame,
    calibration: pd.DataFrame,
    coverage: pd.DataFrame,
    methodology: pd.DataFrame,
) -> None:
    unknown = rebuilt[rebuilt["source_quality"].eq("needs_source_research")].copy()
    with pd.ExcelWriter(output_path, engine="xlsxwriter") as writer:
        rebuilt.to_excel(writer, sheet_name="rebuilt_events", index=False)
        calibration.to_excel(writer, sheet_name="top20_calibration", index=False)
        coverage.to_excel(writer, sheet_name="source_coverage", index=False)
        unknown.to_excel(writer, sheet_name="unknown_source_todo", index=False)
        methodology.to_excel(writer, sheet_name="methodology", index=False)
        for sheet_name, df in {
            "rebuilt_events": rebuilt,
            "top20_calibration": calibration,
            "source_coverage": coverage,
            "unknown_source_todo": unknown,
            "methodology": methodology,
        }.items():
            worksheet = writer.sheets[sheet_name]
            worksheet.freeze_panes(1, 0)
            for index, column in enumerate(df.columns):
                sample = [str(column), *(str(value) for value in df[column].head(100).fillna(""))]
                width = max(12, min(70, max(len(value) for value in sample)))
                worksheet.set_column(index, index, width)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", default=str(runtime_file("btc_events_variant_2_recommended_multihorizon_enriched_sources.xlsx")))
    parser.add_argument("--output", default=str(runtime_file("btc_events_rebuilt_impact_h8_abs4_2026-06-12.xlsx")))
    parser.add_argument("--threshold-pct", type=float, default=4.0)
    args = parser.parse_args()

    input_path = Path(args.input)
    output_path = Path(args.output)
    df = pd.read_excel(input_path, sheet_name="events")
    df = add_path_metrics(df)
    top20 = top20_unique_news(df)
    horizon_hours, calibration, stats = choose_impact_horizon(top20)
    rebuilt = build_rebuilt_events(df, horizon_hours, args.threshold_pct)
    coverage = source_coverage(rebuilt, df, horizon_hours, args.threshold_pct)
    methodology_rows = [
        {"key": "input", "value": str(input_path)},
        {"key": "output", "value": str(output_path)},
        {"key": "dataset_name", "value": "btc_events_rebuilt_impact_h8_abs4"},
        {"key": "top20_selection", "value": "top 20 unique linked news rows by original move_pct"},
        {"key": "horizon_rule", "value": "round(mean plateau hour where top20 abs peak has less than 1 percentage point left to improve)"},
    ]
    methodology_rows.extend({"key": key, "value": value} for key, value in stats.items())
    methodology = pd.DataFrame(methodology_rows)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    write_workbook(output_path, rebuilt, calibration, coverage, methodology)
    print(f"wrote {output_path}")
    print(f"impact_horizon_hours={horizon_hours} threshold_abs_pct={args.threshold_pct} rows={len(rebuilt)}")
    print(rebuilt["source_quality"].value_counts(dropna=False).to_string())


if __name__ == "__main__":
    main()
