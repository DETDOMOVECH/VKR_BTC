from __future__ import annotations

from pathlib import Path
import sys

import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
from project_paths import RUNTIME_OUTPUTS_DIR


FINAL_DIR = RUNTIME_OUTPUTS_DIR

for name in [
    "btc_news_event_risk_management_experiment_15m.xlsx",
    "btc_news_event_risk_management_experiment_1m.xlsx",
    "btc_news_event_timeframe_comparison_15m_vs_1m.xlsx",
]:
    path = FINAL_DIR / name
    xl = pd.ExcelFile(path)
    print("\nFILE", name)
    print("sheets", xl.sheet_names)
    for sheet in xl.sheet_names:
        if any(key in sheet.lower() for key in ("summary", "comparison", "ranking")):
            df = pd.read_excel(path, sheet_name=sheet)
            print("\nSHEET", sheet, df.shape)
            print(df.head(12).to_string(index=False))
