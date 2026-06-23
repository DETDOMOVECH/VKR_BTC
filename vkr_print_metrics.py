from __future__ import annotations

import json
import sys

sys.stdout.reconfigure(encoding="utf-8")

data = json.load(open("vkr_extracted/project_metrics.json", encoding="utf-8"))
print("DB", data["db_counts"])
for wb in data["workbooks"]:
    print("\n", wb["file"].split("runtime_outputs")[-1])
    print("sheets:", wb.get("sheets"))
    for key, value in wb.items():
        if isinstance(value, dict) and "records" in value:
            print("section:", key, "shape:", value["shape"])
            for record in value["records"][:8]:
                print(record)
