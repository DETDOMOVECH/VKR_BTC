from __future__ import annotations

import json
import sys

sys.stdout.reconfigure(encoding="utf-8")
pages = json.load(open("vkr_extracted/pdf_pages.json", encoding="utf-8"))
for page in pages:
    lines = [line.strip() for line in page["text"].splitlines() if line.strip()]
    print("\nPAGE", page["page"])
    print("\n".join(lines[:14]))
