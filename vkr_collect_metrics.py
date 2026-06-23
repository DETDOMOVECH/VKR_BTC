from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pandas as pd

from project_paths import RUNTIME_OUTPUTS_DIR


FINAL_DIR = RUNTIME_OUTPUTS_DIR
OUT = Path("vkr_extracted") / "project_metrics.json"


def read_summary(path: Path) -> dict:
    result: dict = {"file": str(path), "sheets": []}
    if not path.exists():
        result["missing"] = True
        return result
    xl = pd.ExcelFile(path)
    result["sheets"] = xl.sheet_names
    for sheet in xl.sheet_names:
        df = pd.read_excel(path, sheet_name=sheet)
        lower_cols = {str(c).lower(): c for c in df.columns}
        if sheet.lower() in {"summary", "portfolio", "strategy_summary", "strategy_comparison"}:
            result[sheet] = {
                "shape": df.shape,
                "columns": list(map(str, df.columns)),
                "records": df.head(30).where(pd.notna(df), None).to_dict(orient="records"),
            }
        elif "pnl_pct" in lower_cols or "total_pnl_pct" in lower_cols:
            result[sheet] = {
                "shape": df.shape,
                "columns": list(map(str, df.columns)),
                "records": df.head(10).where(pd.notna(df), None).to_dict(orient="records"),
            }
    return result


def db_counts(db_path: Path) -> dict:
    if not db_path.exists():
        return {"missing": True}
    con = sqlite3.connect(db_path)
    tables = [
        "sources",
        "raw_news",
        "normalized_news",
        "candidate_events",
        "llm_evaluations",
        "strategy_signals",
        "paper_trades",
        "quality_reviews",
    ]
    counts = {}
    for table in tables:
        try:
            counts[table] = con.execute(f"select count(*) from {table}").fetchone()[0]
        except sqlite3.Error as exc:
            counts[table] = f"error: {exc}"
    con.close()
    return counts


def main() -> None:
    files = [
        "btc_events_variant_2_recommended_multihorizon_enriched_sources.xlsx",
        "btc_news_event_12h_oracle_llm_backtest.xlsx",
        "btc_news_event_risk_management_experiment_15m.xlsx",
        "btc_news_event_risk_management_experiment_1m.xlsx",
        "btc_news_event_timeframe_comparison_15m_vs_1m.xlsx",
        "btc_news_pipeline_quality_review.xlsx",
        "btc_news_pipeline_signal_backtest.xlsx",
    ]
    data = {
        "db_counts": db_counts(FINAL_DIR / "btc_news_pipeline.sqlite"),
        "workbooks": [read_summary(FINAL_DIR / name) for name in files],
    }
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(data["db_counts"], ensure_ascii=False, indent=2))
    print(f"metrics saved to {OUT}")


if __name__ == "__main__":
    main()
