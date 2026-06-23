"""Enrich BTC volatility events with time-aligned source/event metadata.

The script keeps the original 35 event columns intact and fills AD-AI
(`event`, `event_type`, `source`, `source_type`, `news_time_utc`, `source_url`)
only when the current row is UNKNOWN/blank.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import zipfile
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse
import xml.etree.ElementTree as ET

import xlsxwriter


NS = {"a": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}

EVENT_COLUMNS = [
    "event",
    "event_type",
    "source",
    "source_type",
    "news_time_utc",
    "source_url",
]

MACRO_TYPES = {
    "CPI": "MACRO",
    "PPI": "MACRO",
    "NFP": "MACRO",
    "FOMC": "MACRO",
    "FED": "MACRO",
    "GDP": "MACRO",
    "PCE": "MACRO",
    "RETAIL_SALES": "MACRO",
    "UNEMPLOYMENT": "MACRO",
}

OFFICIAL_SOURCE_MAP = {
    "Bureau of Labour Statistics": ("U.S. Bureau of Labor Statistics", "https://www.bls.gov/"),
    "Bureau of Labor Statistics": ("U.S. Bureau of Labor Statistics", "https://www.bls.gov/"),
    "Federal Reserve": ("Federal Reserve", "https://www.federalreserve.gov/"),
    "Federal Reserve Board": ("Federal Reserve", "https://www.federalreserve.gov/"),
    "Bureau of Economic Analysis": ("U.S. Bureau of Economic Analysis", "https://www.bea.gov/"),
    "U.S. Census Bureau": ("U.S. Census Bureau", "https://www.census.gov/"),
}

GOOD_NEWS_DOMAINS = {
    "coindesk.com": 12,
    "theblock.co": 12,
    "cointelegraph.com": 9,
    "decrypt.co": 9,
    "blockworks.co": 9,
    "benzinga.com": 7,
    "finance.yahoo.com": 6,
    "bloomberg.com": 12,
    "reuters.com": 14,
    "cnbc.com": 8,
    "marketwatch.com": 7,
    "forbes.com": 6,
    "sec.gov": 18,
    "federalreserve.gov": 18,
    "bls.gov": 18,
    "bea.gov": 18,
    "census.gov": 18,
}

EVENT_TYPE_KEYWORDS = [
    ("ETF", re.compile(r"\b(etf|etp|trust|spot bitcoin)\b", re.I)),
    ("REGULATION", re.compile(r"\b(sec|cftc|lawsuit|court|judge|ruling|regulat|enforcement)\b", re.I)),
    ("EXCHANGE", re.compile(r"\b(binance|coinbase|kraken|bybit|ftx|exchange)\b", re.I)),
    ("HACK", re.compile(r"\b(hack|exploit|stolen|breach)\b", re.I)),
    ("MACRO", re.compile(r"\b(fed|fomc|inflation|cpi|ppi|payroll|jobs|rates|rate cut|rate hike)\b", re.I)),
    ("POLITICS", re.compile(r"\b(trump|biden|white house|senate|congress)\b", re.I)),
    ("LIQUIDATION_CASCADE", re.compile(r"\b(liquidation|liquidated|leverage|selloff)\b", re.I)),
]

CRYPTO_RELEVANCE = re.compile(
    r"\b(bitcoin|btc|crypto|cryptocurrency|ether|ethereum|stablecoin|binance|coinbase|bybit|ftx|sec|etf)\b",
    re.I,
)

MANUAL_RULES = [
    {
        "start": "2021-02-08T07:00:00Z",
        "end": "2021-02-08T22:00:00Z",
        "signals": {"BULLISH"},
        "event": "Tesla disclosed a $1.5B bitcoin purchase and said it may accept BTC for vehicle payments",
        "event_type": "CORPORATE_TREASURY",
        "source": "Tesla SEC Form 10-K",
        "source_type": "OFFICIAL_FILING",
        "news_time_utc": "2021-02-08T12:48:00Z",
        "source_url": "https://www.sec.gov/Archives/edgar/data/1318605/000156459021004599/tsla-10k_20201231.htm",
        "score": 88,
    },
    {
        "start": "2021-05-12T21:00:00Z",
        "end": "2021-05-13T12:00:00Z",
        "signals": {"SHORT"},
        "event": "Tesla suspended vehicle purchases using bitcoin, citing fossil-fuel concerns",
        "event_type": "SOCIAL_POST",
        "source": "Elon Musk on X",
        "source_type": "PRIMARY_SOCIAL_POST",
        "news_time_utc": "2021-05-12T22:06:14Z",
        "source_url": "https://twitter.com/elonmusk/status/1392602041025843203",
        "score": 92,
    },
    {
        "start": "2021-05-18T08:00:00Z",
        "end": "2021-05-19T23:00:00Z",
        "signals": {"SHORT"},
        "event": "Chinese industry bodies warned banks and payment firms against crypto-related services",
        "event_type": "REGULATION",
        "source": "Chinese financial industry associations via Reuters/CNBC",
        "source_type": "SRO_STATEMENT_SECONDARY_NEWS",
        "news_time_utc": "2021-05-18T15:31:00Z",
        "source_url": "https://www.cnbc.com/2021/05/18/china-bans-financial-payment-institutions-from-cryptocurrency-business.html",
        "score": 82,
    },
    {
        "start": "2021-05-21T08:00:00Z",
        "end": "2021-05-22T06:00:00Z",
        "signals": {"SHORT"},
        "event": "China State Council committee called for a crackdown on bitcoin mining and trading",
        "event_type": "REGULATION",
        "source": "PRC State Council Financial Stability and Development Committee",
        "source_type": "OFFICIAL_GOVERNMENT_STATEMENT",
        "news_time_utc": "2021-05-21T14:00:00Z",
        "source_url": "http://www.gov.cn/guowuyuan/2021-05/21/content_5610192.htm",
        "score": 90,
    },
    {
        "start": "2021-07-25T12:00:00Z",
        "end": "2021-07-26T18:00:00Z",
        "signals": {"BULLISH"},
        "event": "Report claimed Amazon planned to accept bitcoin payments; Amazon later denied it",
        "event_type": "RUMOR",
        "source": "City A.M. report via Reuters/Yahoo Finance",
        "source_type": "RUMOR_NEWS",
        "news_time_utc": "2021-07-25T19:00:00Z",
        "source_url": "https://finance.yahoo.com/news/amazon-denies-report-accepting-bitcoin-215220283.html",
        "score": 74,
    },
    {
        "start": "2021-09-07T00:00:00Z",
        "end": "2021-09-07T20:00:00Z",
        "signals": {"SHORT"},
        "event": "El Salvador Bitcoin Law took effect; Chivo wallet rollout problems coincided with BTC selloff",
        "event_type": "LEGAL_TENDER_ADOPTION",
        "source": "El Salvador Bitcoin Law / Reuters-CNBC coverage",
        "source_type": "LEGAL_EVENT_SECONDARY_NEWS",
        "news_time_utc": "2021-09-07T06:00:00Z",
        "source_url": "https://www.cnbc.com/2021/09/07/bitcoin-retreats-from-the-highest-level-since-may-as-el-salvador-adopts-it-as-legal-tender.html",
        "score": 78,
    },
    {
        "start": "2022-06-12T20:00:00Z",
        "end": "2022-06-14T06:00:00Z",
        "signals": {"SHORT"},
        "event": "Celsius paused withdrawals, swaps, and transfers citing extreme market conditions",
        "event_type": "EXCHANGE",
        "source": "Celsius Network blog",
        "source_type": "OFFICIAL_COMPANY_BLOG",
        "news_time_utc": "2022-06-13T02:10:00Z",
        "source_url": "https://blog.celsius.network/a-memo-to-the-celsius-community-59532a06ecc6",
        "score": 92,
    },
    {
        "start": "2024-08-04T18:00:00Z",
        "end": "2024-08-05T18:00:00Z",
        "signals": {"SHORT"},
        "event": "Global risk-asset selloff and yen carry-trade unwind hit crypto markets",
        "event_type": "MACRO_MARKET_STRESS",
        "source": "CNBC",
        "source_type": "WIRE_OR_MAJOR_MEDIA",
        "news_time_utc": "2024-08-05T03:43:00Z",
        "source_url": "https://www.cnbc.com/2024/08/04/crypto-plunge-wipes-out-270-billion-in-value-as-bitcoin-ether-plunge.html",
        "score": 76,
    },
]


@dataclass
class Match:
    event: str
    event_type: str
    source: str
    source_type: str
    news_time_utc: str
    source_url: str
    score: float
    method: str


def col_to_idx(ref: str) -> int:
    letters = "".join(ch for ch in ref if ch.isalpha())
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch.upper()) - 64
    return n - 1


def read_xlsx(path: Path) -> tuple[list[str], list[list[str]]]:
    with zipfile.ZipFile(path) as z:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.findall("a:si", NS):
                shared.append("".join((t.text or "") for t in si.findall(".//a:t", NS)))

        sheet_name = "xl/worksheets/sheet1.xml"
        root = ET.fromstring(z.read(sheet_name))
        parsed_rows: list[list[str]] = []
        for row in root.findall("a:sheetData/a:row", NS):
            values: list[str] = []
            for cell in row.findall("a:c", NS):
                idx = col_to_idx(cell.get("r", "A1"))
                while len(values) <= idx:
                    values.append("")
                value_node = cell.find("a:v", NS)
                value = "" if value_node is None else value_node.text or ""
                if cell.get("t") == "s" and value:
                    value = shared[int(value)]
                values[idx] = value
            parsed_rows.append(values)

    if not parsed_rows:
        return [], []
    header = parsed_rows[0]
    width = len(header)
    rows = [row + [""] * (width - len(row)) for row in parsed_rows[1:]]
    return header, rows


def parse_utc(value: str) -> datetime | None:
    if not value:
        return None
    text = value.strip()
    for suffix in (".000Z", "Z"):
        if text.endswith(suffix):
            text = text[: -len(suffix)] + "+00:00"
            break
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def iso_z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def normalize_num(value: str) -> float | str:
    if value == "":
        return ""
    try:
        number = float(value)
    except ValueError:
        return value
    if math.isfinite(number):
        return number
    return value


def domain_from_url(url: str) -> str:
    host = urlparse(url).netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    return host


def source_name_from_domain(domain: str) -> str:
    if not domain:
        return "UNKNOWN"
    parts = domain.split(".")
    if len(parts) >= 2:
        return parts[-2].replace("-", " ").title()
    return domain.title()


def classify_event_type(text: str, fallback: str = "UNKNOWN") -> str:
    for event_type, pattern in EVENT_TYPE_KEYWORDS:
        if pattern.search(text):
            return event_type
    return fallback


def load_macro_events(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    events = []
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            dt = parse_utc(row.get("date_utc", ""))
            if not dt:
                continue
            title = row.get("title", "").strip()
            if not title:
                continue
            row["_dt"] = dt
            events.append(row)
    return events


def macro_match(row: list[str], header: list[str], macro_events: list[dict[str, str]]) -> Match | None:
    event_dt = parse_utc(row[header.index("event_time_utc")])
    if not event_dt:
        return None

    best: tuple[float, dict[str, str]] | None = None
    for macro in macro_events:
        release_dt: datetime = macro["_dt"]  # type: ignore[assignment]
        # Hourly market windows often start before a 13:30/14:00 release. Keep this tight.
        if not (event_dt - timedelta(hours=1) <= release_dt <= event_dt + timedelta(hours=4)):
            continue
        delta_minutes = abs((release_dt - event_dt).total_seconds()) / 60.0
        importance = float(macro.get("importance") or 0)
        surprise = abs(float(macro.get("surprise") or 0)) if (macro.get("surprise") or "").replace(".", "", 1).replace("-", "", 1).isdigit() else 0.0
        direction = macro.get("btc_direction_rule_based", "")
        signal = row[header.index("signal")]
        direction_bonus = 8 if (direction == "LONG" and signal == "BULLISH") or (direction == "SHORT" and signal == "SHORT") else 0
        score = 35 + importance * 8 + max(0.0, 20 - delta_minutes / 6) + min(12.0, surprise / 10.0) + direction_bonus
        if best is None or score > best[0]:
            best = (score, macro)

    if not best or best[0] < 48:
        return None

    score, macro = best
    source_raw = macro.get("source", "").strip()
    source, url = OFFICIAL_SOURCE_MAP.get(source_raw, (source_raw or "Official macro source", macro.get("source_url", "")))
    if not url:
        url = macro.get("source_url", "")
    period = macro.get("period", "").strip()
    actual = macro.get("actual", "").strip()
    forecast = macro.get("forecast", "").strip()
    unit = macro.get("unit", "").strip()
    fact_bits = []
    if period:
        fact_bits.append(period)
    if actual:
        fact_bits.append(f"actual {actual}{unit}")
    if forecast:
        fact_bits.append(f"forecast {forecast}{unit}")
    suffix = f" ({'; '.join(fact_bits)})" if fact_bits else ""
    macro_type = macro.get("macro_type", "").strip().upper()
    return Match(
        event=f"{macro.get('title', '').strip()}{suffix}",
        event_type=MACRO_TYPES.get(macro_type, "MACRO"),
        source=source,
        source_type="OFFICIAL_MACRO_SOURCE",
        news_time_utc=iso_z(macro["_dt"]),  # type: ignore[arg-type]
        source_url=url,
        score=score,
        method="macro_calendar",
    )


def manual_match(row: list[str], header: list[str]) -> Match | None:
    event_dt = parse_utc(row[header.index("event_time_utc")])
    if not event_dt:
        return None
    signal = row[header.index("signal")]
    for rule in MANUAL_RULES:
        start = parse_utc(str(rule["start"]))
        end = parse_utc(str(rule["end"]))
        if not start or not end:
            continue
        signals = rule.get("signals")
        if signals and signal not in signals:
            continue
        if start <= event_dt <= end:
            return Match(
                event=str(rule["event"]),
                event_type=str(rule["event_type"]),
                source=str(rule["source"]),
                source_type=str(rule["source_type"]),
                news_time_utc=str(rule["news_time_utc"]),
                source_url=str(rule["source_url"]),
                score=float(rule["score"]),
                method="manual_high_confidence",
            )
    return None


def load_gdelt_rows(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    rows = []
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            dt = parse_utc(row.get("date_utc", ""))
            title = row.get("title", "").strip()
            url = row.get("url", "").strip()
            if not dt or not title or not url:
                continue
            row["_dt"] = dt
            row["_domain"] = row.get("domain", "").strip().lower() or domain_from_url(url)
            rows.append(row)
    return rows


def gdelt_local_match(row: list[str], header: list[str], gdelt_rows: list[dict[str, str]]) -> Match | None:
    event_dt = parse_utc(row[header.index("event_time_utc")])
    if not event_dt:
        return None
    signal = row[header.index("signal")]

    best: tuple[float, dict[str, str]] | None = None
    for news in gdelt_rows:
        news_dt: datetime = news["_dt"]  # type: ignore[assignment]
        if not (event_dt - timedelta(hours=3) <= news_dt <= event_dt + timedelta(hours=6)):
            continue
        title = news.get("title", "")
        if not CRYPTO_RELEVANCE.search(title):
            continue
        domain = news.get("_domain", "")
        delta_hours = abs((news_dt - event_dt).total_seconds()) / 3600.0
        score = 20 + max(0.0, 20 - delta_hours * 3)
        score += GOOD_NEWS_DOMAINS.get(domain, 4)
        if news.get("bitcoin_relevance") == "BITCOIN_SPECIFIC":
            score += 8
        direction = news.get("btc_direction_rule_based", "")
        if (direction == "LONG" and signal == "BULLISH") or (direction == "SHORT" and signal == "SHORT"):
            score += 8
        if "approval" in title.lower() or "reject" in title.lower() or "lawsuit" in title.lower():
            score += 4
        if best is None or score > best[0]:
            best = (score, news)

    if not best or best[0] < 43:
        return None

    score, news = best
    domain = news.get("_domain", "")
    source_type = "OFFICIAL_SOURCE" if domain in {"sec.gov", "federalreserve.gov", "bls.gov", "bea.gov"} else "NEWS_ARTICLE_GDELT"
    category = news.get("sec_category", "")
    fallback = "REGULATION" if "SEC" in category else "UNKNOWN"
    return Match(
        event=news.get("title", "").strip(),
        event_type=classify_event_type(" ".join([news.get("title", ""), category]), fallback),
        source=source_name_from_domain(domain),
        source_type=source_type,
        news_time_utc=iso_z(news["_dt"]),  # type: ignore[arg-type]
        source_url=news.get("url", "").strip(),
        score=score,
        method="local_gdelt_sec_crypto",
    )


def is_unknown(row: list[str], header: list[str]) -> bool:
    idx = header.index("event")
    value = row[idx].strip() if idx < len(row) else ""
    return value == "" or value.upper() == "UNKNOWN"


def apply_match(row: list[str], header: list[str], match: Match) -> None:
    values = {
        "event": match.event,
        "event_type": match.event_type,
        "source": match.source,
        "source_type": match.source_type,
        "news_time_utc": match.news_time_utc,
        "source_url": match.source_url,
    }
    for name, value in values.items():
        row[header.index(name)] = value


def write_workbook(path: Path, header: list[str], rows: list[list[str]], source_inventory: list[dict[str, str]]) -> None:
    workbook = xlsxwriter.Workbook(str(path))
    ws = workbook.add_worksheet("events")
    inv = workbook.add_worksheet("source_inventory")

    header_fmt = workbook.add_format({"bold": True, "bg_color": "#E8EEF7", "border": 1})
    price_fmt = workbook.add_format({"num_format": "0.00"})
    pct_fmt = workbook.add_format({"num_format": "0.000000"})
    int_fmt = workbook.add_format({"num_format": "0"})

    for col, name in enumerate(header):
        ws.write(0, col, name, header_fmt)
    for r_idx, row in enumerate(rows, start=1):
        for c_idx, value in enumerate(row):
            column = header[c_idx]
            fmt = None
            if column == "rank":
                fmt = int_fmt
            elif column == "move_pct" or column.startswith("change_"):
                fmt = pct_fmt
            elif column == "entry_price" or column.startswith("price_"):
                fmt = price_fmt
            out_value = normalize_num(value) if c_idx < header.index("event") else value
            ws.write(r_idx, c_idx, out_value, fmt)
    ws.freeze_panes(1, 0)
    ws.autofilter(0, 0, len(rows), len(header) - 1)
    for c_idx, name in enumerate(header):
        width = max(11, min(55, len(name) + 2))
        if name in {"event", "source_url"}:
            width = 55
        ws.set_column(c_idx, c_idx, width)

    inv_header = ["source", "source_type", "domain", "rows", "first_news_time_utc", "last_news_time_utc", "sample_url"]
    for col, name in enumerate(inv_header):
        inv.write(0, col, name, header_fmt)
    for r_idx, item in enumerate(source_inventory, start=1):
        for c_idx, name in enumerate(inv_header):
            inv.write(r_idx, c_idx, item.get(name, ""))
    inv.freeze_panes(1, 0)
    inv.autofilter(0, 0, len(source_inventory), len(inv_header) - 1)
    inv.set_column(0, 2, 28)
    inv.set_column(3, 5, 18)
    inv.set_column(6, 6, 70)
    workbook.close()


def build_source_inventory(header: list[str], rows: list[list[str]]) -> list[dict[str, str]]:
    buckets: dict[tuple[str, str, str], dict[str, object]] = {}
    source_i = header.index("source")
    type_i = header.index("source_type")
    time_i = header.index("news_time_utc")
    url_i = header.index("source_url")
    event_i = header.index("event")
    for row in rows:
        source = row[source_i].strip()
        if not source or source == "UNKNOWN" or row[event_i].strip() == "UNKNOWN":
            continue
        source_type = row[type_i].strip() or "UNKNOWN"
        url = row[url_i].strip()
        domain = domain_from_url(url)
        key = (source, source_type, domain)
        bucket = buckets.setdefault(
            key,
            {"count": 0, "times": [], "sample_url": url},
        )
        bucket["count"] = int(bucket["count"]) + 1
        news_time = row[time_i].strip()
        if news_time:
            bucket["times"].append(news_time)  # type: ignore[union-attr]
        if not bucket.get("sample_url") and url:
            bucket["sample_url"] = url

    items = []
    for (source, source_type, domain), bucket in buckets.items():
        times = sorted(bucket["times"])  # type: ignore[arg-type]
        items.append(
            {
                "source": source,
                "source_type": source_type,
                "domain": domain,
                "rows": str(bucket["count"]),
                "first_news_time_utc": times[0] if times else "",
                "last_news_time_utc": times[-1] if times else "",
                "sample_url": str(bucket.get("sample_url", "")),
            }
        )
    return sorted(items, key=lambda item: (-int(item["rows"]), item["source"], item["domain"]))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--macro-csv",
        type=Path,
        default=Path("tv_economic_calendar_macro_high.csv"),
    )
    parser.add_argument(
        "--gdelt-local-csv",
        type=Path,
        default=Path("gdelt_sec_crypto_news_raw.csv"),
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    header, rows = read_xlsx(args.input)
    if not header:
        raise RuntimeError(f"Empty workbook: {args.input}")
    for column in EVENT_COLUMNS + ["event_time_utc", "signal"]:
        if column not in header:
            raise RuntimeError(f"Missing required column: {column}")

    macro_events = load_macro_events(args.macro_csv)
    gdelt_rows = load_gdelt_rows(args.gdelt_local_csv)

    before_known = sum(1 for row in rows if not is_unknown(row, header))
    methods = Counter()
    filled_examples = []

    for row in rows:
        if not is_unknown(row, header):
            methods["preserved_existing"] += 1
            continue
        match = manual_match(row, header)
        if match is None:
            match = macro_match(row, header, macro_events)
        if match is None:
            match = gdelt_local_match(row, header, gdelt_rows)
        if match is None:
            methods["still_unknown"] += 1
            continue
        apply_match(row, header, match)
        methods[match.method] += 1
        if len(filled_examples) < 12:
            filled_examples.append(
                {
                    "event_time_utc": row[header.index("event_time_utc")],
                    "signal": row[header.index("signal")],
                    "event": match.event,
                    "source": match.source,
                    "news_time_utc": match.news_time_utc,
                    "method": match.method,
                    "score": round(match.score, 2),
                }
            )

    source_inventory = build_source_inventory(header, rows)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    write_workbook(args.output, header, rows, source_inventory)

    after_known = sum(1 for row in rows if not is_unknown(row, header))
    summary = {
        "input": str(args.input),
        "output": str(args.output),
        "rows": len(rows),
        "known_before": before_known,
        "known_after": after_known,
        "newly_filled": after_known - before_known,
        "still_unknown": len(rows) - after_known,
        "methods": dict(methods),
        "distinct_sources": len(source_inventory),
        "source_type_counts": dict(Counter(item["source_type"] for item in source_inventory)),
        "filled_examples": filled_examples,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
