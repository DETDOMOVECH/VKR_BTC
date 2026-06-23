"""Smoke-test BTC-impact source parsers for one local day.

Input:
  runtime_outputs/btc_source_registry_expanded.xlsx

Output workbook:
  - source_registry_tested: original source registry + parser status/reason columns
  - events_today: relevant items for the requested local day, with fallback generic daily items
  - parser_summary: compact counts
"""

from __future__ import annotations

import argparse
import concurrent.futures as futures
import email.utils
import json
import math
import re
import socket
import ssl
import time
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET

from bs4 import BeautifulSoup
import xlsxwriter

from project_paths import runtime_file


INPUT_XLSX = runtime_file("btc_source_registry_expanded.xlsx")
OUTPUT_XLSX = runtime_file("btc_source_registry_parser_test_2026-05-16.xlsx")

NS = {
    "a": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
}

BASE_HEADERS = [
    "source",
    "source_type",
    "domain",
    "origin",
    "similar_to",
    "rows_in_events",
    "priority",
    "monitor_method",
    "parser_mode",
    "realtime_feasibility",
    "endpoint_seed",
    "event_types",
    "notes",
]

TEST_HEADERS = [
    "parser_status",
    "parser_reason",
    "tested_at_utc",
    "parser_url_used",
    "http_status",
    "items_seen_count",
    "items_today_count",
    "relevant_today_count",
    "fallback_today_count",
    "latest_item_time_utc",
    "latest_item_title",
    "latest_item_url",
]

EVENT_HEADERS = [
    "source",
    "source_type",
    "domain",
    "priority",
    "origin",
    "item_time_utc",
    "is_relevant",
    "matched_keywords",
    "title",
    "url",
    "parser_status",
    "parser_url_used",
]

USER_AGENT = "btc-source-monitor/0.1 (+research parser smoke test)"

KEYWORDS = {
    "bitcoin": r"\bbitcoin\b|\bbtc\b",
    "crypto": r"\bcrypto(?:currency|currencies)?\b|\bdigital asset",
    "ethereum": r"\bethereum\b|\bether\b|\beth\b",
    "stablecoin": r"\bstablecoin\b|\busdt\b|\busdc\b|\btether\b",
    "etf": r"\betf\b|\betp\b|\bspot bitcoin\b",
    "exchange": r"\bbinance\b|\bcoinbase\b|\bkraken\b|\bbybit\b|\bokx\b|\bbitfinex\b|\bexchange\b|\bftx\b|\bsbf\b|\bsam bankman-fried\b",
    "hack": r"\bhack(?:ed|ers|ing)?\b|\bexploit\b|\bstolen\b|\bbreach\b",
    "regulation": r"\bsec\b|\bcftc\b|\bofac\b|\btreasury\b|\bsanction\b|\blawsuit\b|\bcourt\b|\bregulat",
    "macro": r"\bfed\b|\bfomc\b|\bcpi\b|\bppi\b|\bpce\b|\bnfp\b|\bpayroll\b|\binflation\b|\brates?\b",
    "politics": r"\btrump\b|\bwhite house\b|\bchina\b|\btariff\b|\bcongress\b|\bsenate\b",
    "liquidity": r"\bliquidation\b|\bleverage\b|\bwithdrawal\b|\bwithdrawals\b|\binsolvency\b|\bbankruptcy\b|\b3ac\b|\bthree arrows\b|\bcontagion\b",
}

KEYWORD_PATTERNS = {name: re.compile(pattern, re.I) for name, pattern in KEYWORDS.items()}
IRRELEVANT_PATTERNS = [
    re.compile(r"\bbitcoin open\b.*\bgolf\b", re.I),
    re.compile(r"\bgolf club\b", re.I),
    re.compile(r"\bconference\b|\bmeetup\b|\btickets?\b", re.I),
    re.compile(r"\bai jailbreaking\b|\bchatbot\b", re.I),
]

SKIP_METHOD_PATTERNS = [
    ("requires_login_or_api", re.compile(r"browser_session|x_api|social_api|requires_login|requires_api", re.I)),
    ("requires_paid_vendor_or_subscription", re.compile(r"paid_feed|low_without_subscription|vendor", re.I)),
    ("requires_api_key", re.compile(r"requires_key", re.I)),
]

RSS_CANDIDATES = {
    "coindesk.com": ["https://www.coindesk.com/arc/outboundfeeds/rss/"],
    "cointelegraph.com": ["https://cointelegraph.com/rss"],
    "theblock.co": ["https://www.theblock.co/rss.xml"],
    "decrypt.co": ["https://decrypt.co/feed"],
    "blockworks.co": ["https://blockworks.co/feed"],
    "bitcoinmagazine.com": ["https://bitcoinmagazine.com/.rss/full/"],
    "cryptoslate.com": ["https://cryptoslate.com/feed/"],
    "cryptobriefing.com": ["https://cryptobriefing.com/feed/"],
    "benzinga.com": ["https://www.benzinga.com/markets/cryptocurrency/feed"],
    "fxstreet.com": ["https://www.fxstreet.com/rss/cryptocurrencies"],
    "marketwatch.com": ["https://feeds.marketwatch.com/marketwatch/marketpulse/"],
    "cnbc.com": ["https://www.cnbc.com/id/10000664/device/rss/rss.html", "https://www.cnbc.com/id/19854910/device/rss/rss.html"],
    "apnews.com": ["https://apnews.com/hub/apf-business?output=rss"],
    "finance.yahoo.com": ["https://finance.yahoo.com/news/rssindex"],
    "bbc.com": ["https://feeds.bbci.co.uk/news/business/rss.xml"],
    "asia.nikkei.com": ["https://asia.nikkei.com/rss/feed/nar"],
    "scmp.com": ["https://www.scmp.com/rss/92/feed"],
    "axios.com": ["https://www.axios.com/feeds/feed.rss"],
    "semafor.com": ["https://www.semafor.com/rss.xml"],
    "fortune.com": ["https://fortune.com/feed/"],
    "businessinsider.com": ["https://markets.businessinsider.com/rss/news"],
    "barrons.com": ["https://www.barrons.com/rss"],
    "forexlive.com": ["https://www.forexlive.com/feed/"],
    "dailyfx.com": ["https://www.dailyfx.com/feeds/market-news"],
    "investopedia.com": ["https://www.investopedia.com/feedbuilder/feed/getfeed?feedName=markets"],
    "ecb.europa.eu": ["https://www.ecb.europa.eu/rss/press.html"],
    "imf.org": ["https://www.imf.org/en/News/rss"],
    "bis.org": ["https://www.bis.org/list/press_releases/index.rss"],
    "federalreserve.gov": ["https://www.federalreserve.gov/feeds/press_all.xml", "https://www.federalreserve.gov/feeds/monetary.xml"],
    "sec.gov": ["https://www.sec.gov/news/pressreleases.rss", "https://www.sec.gov/news/litigationreleases.rss"],
    "cftc.gov": ["https://www.cftc.gov/RSS/PressReleases.xml"],
    "justice.gov": ["https://www.justice.gov/news/rss.xml"],
    "whitehouse.gov": ["https://www.whitehouse.gov/briefing-room/feed/"],
    "coinbase.com": ["https://www.coinbase.com/blog/rss.xml"],
    "kraken.com": ["https://blog.kraken.com/feed"],
    "bitfinex.com": ["https://blog.bitfinex.com/feed/"],
    "tether.to": ["https://tether.to/en/news/feed/"],
    "circle.com": ["https://www.circle.com/blog/rss.xml"],
    "protos.com": ["https://protos.com/feed/"],
    "forextv.com": ["https://forextv.com/category/bitcoin-news/feed/"],
    "forbes.com": ["https://www.forbes.com/crypto-blockchain/feed/"],
}


@dataclass
class Item:
    title: str
    url: str
    published_utc: str = ""
    matched_keywords: list[str] = field(default_factory=list)
    is_relevant: bool = False


@dataclass
class SourceResult:
    source: dict[str, str]
    parser_status: str
    parser_reason: str
    tested_at_utc: str
    parser_url_used: str = ""
    http_status: str = ""
    items_seen_count: int = 0
    items_today_count: int = 0
    relevant_today_count: int = 0
    fallback_today_count: int = 0
    latest_item_time_utc: str = ""
    latest_item_title: str = ""
    latest_item_url: str = ""
    events: list[Item] = field(default_factory=list)


def col_to_idx(ref: str) -> int:
    n = 0
    for ch in "".join(c for c in ref if c.isalpha()):
        n = n * 26 + ord(ch.upper()) - 64
    return n - 1


def read_sheet(path: Path, sheet_name: str) -> list[dict[str, str]]:
    with zipfile.ZipFile(path) as z:
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        relmap = {rel.attrib["Id"]: rel.attrib["Target"] for rel in rels.findall("rel:Relationship", NS)}
        target = ""
        for sheet in wb.findall("a:sheets/a:sheet", NS):
            if sheet.attrib["name"] == sheet_name:
                rid = sheet.attrib["{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"]
                target = relmap[rid]
                break
        if not target:
            raise RuntimeError(f"Sheet not found: {sheet_name}")

        shared: list[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.findall("a:si", NS):
                shared.append("".join((t.text or "") for t in si.findall(".//a:t", NS)))

        sheet_path = "xl/" + target.lstrip("/") if not target.startswith("xl/") else target
        root = ET.fromstring(z.read(sheet_path))
        rows: list[list[str]] = []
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
            rows.append(values)
    header = rows[0]
    result = []
    for row in rows[1:]:
        padded = row + [""] * (len(header) - len(row))
        result.append(dict(zip(header, padded)))
    return result


def iso_z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_date(value: str) -> datetime | None:
    text = (value or "").strip()
    if not text:
        return None
    if text.endswith(".000Z"):
        text = text[:-5] + "+00:00"
    elif text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = email.utils.parsedate_to_datetime(text)
    except (TypeError, ValueError):
        parsed = None
    if parsed is None:
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def http_get(url: str, timeout: float) -> tuple[bytes, int, str]:
    req = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/rss+xml,application/xml;q=0.9,*/*;q=0.8"})
    context = ssl.create_default_context()
    with urlopen(req, timeout=timeout, context=context) as response:
        content_type = response.headers.get("Content-Type", "")
        status = getattr(response, "status", 200)
        return response.read(1_500_000), int(status), content_type


def text_of(node: ET.Element, tag_names: list[str]) -> str:
    for tag in tag_names:
        found = node.find(tag)
        if found is not None and found.text:
            return found.text.strip()
    return ""


def parse_rss_or_atom(data: bytes, base_url: str) -> list[Item]:
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return []

    items: list[Item] = []
    # RSS.
    for node in root.findall(".//item"):
        title = text_of(node, ["title"])
        link = text_of(node, ["link"])
        guid = text_of(node, ["guid"])
        pub = text_of(node, ["pubDate", "date", "{http://purl.org/dc/elements/1.1/}date"])
        if title or link:
            items.append(Item(title=title, url=link or guid, published_utc=iso_z(parse_date(pub)) if parse_date(pub) else ""))

    # Atom with namespace or without.
    for node in root.findall(".//{http://www.w3.org/2005/Atom}entry") + root.findall(".//entry"):
        title = text_of(node, ["{http://www.w3.org/2005/Atom}title", "title"])
        link = ""
        for link_node in node.findall("{http://www.w3.org/2005/Atom}link") + node.findall("link"):
            href = link_node.attrib.get("href", "")
            rel = link_node.attrib.get("rel", "alternate")
            if href and rel == "alternate":
                link = href
                break
        pub = text_of(node, ["{http://www.w3.org/2005/Atom}published", "{http://www.w3.org/2005/Atom}updated", "published", "updated"])
        if title or link:
            items.append(Item(title=title, url=urljoin(base_url, link), published_utc=iso_z(parse_date(pub)) if parse_date(pub) else ""))
    return dedup_items(items)


def parse_json_ld(html: str, base_url: str) -> list[Item]:
    soup = BeautifulSoup(html, "html.parser")
    items: list[Item] = []
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = script.string or script.get_text(" ", strip=True)
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        objects = data if isinstance(data, list) else [data]
        expanded: list[dict[str, Any]] = []
        for obj in objects:
            if isinstance(obj, dict) and isinstance(obj.get("@graph"), list):
                expanded.extend(x for x in obj["@graph"] if isinstance(x, dict))
            elif isinstance(obj, dict):
                expanded.append(obj)
        for obj in expanded:
            typ = obj.get("@type")
            types = typ if isinstance(typ, list) else [typ]
            if not any(t in {"NewsArticle", "Article", "BlogPosting", "ReportageNewsArticle"} for t in types):
                continue
            title = str(obj.get("headline") or obj.get("name") or "").strip()
            url = str(obj.get("url") or obj.get("mainEntityOfPage") or "").strip()
            if isinstance(obj.get("mainEntityOfPage"), dict):
                url = str(obj["mainEntityOfPage"].get("@id") or url)
            published = str(obj.get("datePublished") or obj.get("dateModified") or "").strip()
            if title or url:
                dt = parse_date(published)
                items.append(Item(title=title, url=urljoin(base_url, url), published_utc=iso_z(dt) if dt else ""))
    return dedup_items(items)


def parse_html_links(html: str, base_url: str) -> list[Item]:
    soup = BeautifulSoup(html, "html.parser")
    items = parse_json_ld(html, base_url)

    for article in soup.find_all(["article", "li", "div"], limit=250):
        link_node = article.find("a", href=True)
        if not link_node:
            continue
        title = link_node.get_text(" ", strip=True)
        if len(title) < 12:
            heading = article.find(["h1", "h2", "h3", "h4"])
            if heading:
                title = heading.get_text(" ", strip=True)
        if len(title) < 12:
            continue
        href = urljoin(base_url, link_node["href"])
        time_node = article.find("time")
        dt = None
        if time_node:
            dt = parse_date(time_node.get("datetime") or time_node.get_text(" ", strip=True))
        items.append(Item(title=title, url=href, published_utc=iso_z(dt) if dt else ""))

    # Single article page fallback.
    if not items:
        title = ""
        if soup.find("h1"):
            title = soup.find("h1").get_text(" ", strip=True)
        if not title and soup.title:
            title = soup.title.get_text(" ", strip=True)
        pub = ""
        for selector in [
            ("meta", {"property": "article:published_time"}),
            ("meta", {"name": "date"}),
            ("meta", {"name": "pubdate"}),
            ("meta", {"name": "publish-date"}),
        ]:
            node = soup.find(*selector)
            if node and node.get("content"):
                pub = node["content"]
                break
        dt = parse_date(pub)
        if title:
            items.append(Item(title=title, url=base_url, published_utc=iso_z(dt) if dt else ""))
    return dedup_items(items)


def dedup_items(items: list[Item]) -> list[Item]:
    seen = set()
    result = []
    for item in items:
        key = (item.title.strip().lower(), item.url.strip().lower())
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def split_endpoint_seed(seed: str) -> list[str]:
    parts = []
    for raw in re.split(r"\s*;\s*|\s*,\s*(?=https?://)", seed or ""):
        raw = raw.strip()
        if raw.startswith("http://") or raw.startswith("https://"):
            parts.append(raw)
    return parts


def candidate_urls(source: dict[str, str]) -> list[str]:
    domain = source.get("domain", "").strip().lower()
    seed_urls = split_endpoint_seed(source.get("endpoint_seed", ""))
    urls: list[str] = []
    urls.extend(RSS_CANDIDATES.get(domain, []))
    urls.extend(seed_urls)
    if domain and not urls:
        urls.append("https://" + domain)
    deduped = []
    for url in urls:
        if url and url not in deduped:
            deduped.append(url)
    return deduped[:4]


def match_keywords(item: Item) -> None:
    text = f"{item.title} {item.url}"
    matches = [name for name, pattern in KEYWORD_PATTERNS.items() if pattern.search(text)]
    if any(pattern.search(text) for pattern in IRRELEVANT_PATTERNS):
        item.matched_keywords = []
        item.is_relevant = False
        return
    item.matched_keywords = matches
    item.is_relevant = bool(matches)


def within_window(item: Item, start_utc: datetime, end_utc: datetime) -> bool:
    if not item.published_utc:
        return False
    dt = parse_date(item.published_utc)
    return bool(dt and start_utc <= dt <= end_utc)


def sort_items(items: list[Item]) -> list[Item]:
    def key(item: Item) -> tuple[int, str]:
        return (0 if item.published_utc else 1, item.published_utc)

    return sorted(items, key=key, reverse=True)


def skip_reason(source: dict[str, str]) -> str | None:
    text = " ".join([source.get("monitor_method", ""), source.get("parser_mode", ""), source.get("realtime_feasibility", ""), source.get("source_type", "")])
    for reason, pattern in SKIP_METHOD_PATTERNS:
        if pattern.search(text):
            return reason
    return None


def fetch_source(source: dict[str, str], start_utc: datetime, end_utc: datetime, timeout: float) -> SourceResult:
    tested_at = iso_z(datetime.now(timezone.utc))
    reason = skip_reason(source)
    if reason:
        return SourceResult(source=source, parser_status="skipped", parser_reason=reason, tested_at_utc=tested_at)

    urls = candidate_urls(source)
    if not urls:
        return SourceResult(source=source, parser_status="failed", parser_reason="no_endpoint_seed_or_domain", tested_at_utc=tested_at)

    last_error = ""
    for url in urls:
        try:
            data, status, content_type = http_get(url, timeout)
        except HTTPError as exc:
            if exc.code in {401, 403}:
                return SourceResult(source=source, parser_status="blocked", parser_reason=f"http_{exc.code}", tested_at_utc=tested_at, parser_url_used=url, http_status=str(exc.code))
            if exc.code == 404:
                last_error = f"http_404 at {url}"
                continue
            if exc.code == 429:
                return SourceResult(source=source, parser_status="rate_limited", parser_reason="http_429", tested_at_utc=tested_at, parser_url_used=url, http_status="429")
            last_error = f"http_{exc.code} at {url}"
            continue
        except (URLError, TimeoutError, socket.timeout) as exc:
            last_error = f"network_error: {type(exc).__name__}"
            continue
        except Exception as exc:  # noqa: BLE001
            last_error = f"fetch_error: {type(exc).__name__}"
            continue

        text = data.decode("utf-8", "replace")
        items = parse_rss_or_atom(data, url)
        parser_kind = "rss_or_atom"
        if not items:
            parser_kind = "html"
            items = parse_html_links(text, url)
        if not items:
            last_error = f"no_parseable_items content_type={content_type[:80]}"
            continue

        for item in items:
            match_keywords(item)
        today_items = [item for item in items if within_window(item, start_utc, end_utc)]
        relevant_today = [item for item in today_items if item.is_relevant]
        fallback_today = [item for item in today_items if not item.is_relevant]
        selected = sort_items(relevant_today)[:2]
        if not selected:
            selected = sort_items(fallback_today)[:2]
        latest = sort_items([item for item in items if item.published_utc])[:1]
        status_text = "ok_relevant_today" if relevant_today else ("ok_fallback_today" if fallback_today else "ok_no_today_items")
        reason_text = parser_kind if selected or today_items else f"{parser_kind}; parsed items but no dated items in requested day"
        return SourceResult(
            source=source,
            parser_status=status_text,
            parser_reason=reason_text,
            tested_at_utc=tested_at,
            parser_url_used=url,
            http_status=str(status),
            items_seen_count=len(items),
            items_today_count=len(today_items),
            relevant_today_count=len(relevant_today),
            fallback_today_count=len(fallback_today),
            latest_item_time_utc=latest[0].published_utc if latest else "",
            latest_item_title=latest[0].title if latest else "",
            latest_item_url=latest[0].url if latest else "",
            events=selected,
        )

    return SourceResult(source=source, parser_status="failed", parser_reason=last_error or "all_candidate_urls_failed", tested_at_utc=tested_at)


def write_output(path: Path, results: list[SourceResult], start_utc: datetime, end_utc: datetime) -> None:
    workbook = xlsxwriter.Workbook(str(path))
    registry = workbook.add_worksheet("source_registry_tested")
    events = workbook.add_worksheet("events_today")
    summary = workbook.add_worksheet("parser_summary")

    header_fmt = workbook.add_format({"bold": True, "bg_color": "#E8EEF7", "border": 1})
    wrap = workbook.add_format({"text_wrap": True, "valign": "top"})
    int_fmt = workbook.add_format({"num_format": "0"})

    source_headers = BASE_HEADERS + TEST_HEADERS
    for c, name in enumerate(source_headers):
        registry.write(0, c, name, header_fmt)
    for r, result in enumerate(results, start=1):
        source = result.source
        row = {**source}
        for name in TEST_HEADERS:
            row[name] = str(getattr(result, name))
        for c, name in enumerate(source_headers):
            value = row.get(name, "")
            if name in {"rows_in_events", "items_seen_count", "items_today_count", "relevant_today_count", "fallback_today_count"}:
                try:
                    registry.write_number(r, c, int(float(value)), int_fmt)
                    continue
                except ValueError:
                    pass
            registry.write(r, c, value, wrap if name in {"notes", "endpoint_seed", "parser_reason", "latest_item_title", "latest_item_url"} else None)
    registry.freeze_panes(1, 0)
    registry.autofilter(0, 0, len(results), len(source_headers) - 1)
    for idx, name in enumerate(source_headers):
        width = 16
        if name in {"source", "source_type", "similar_to", "event_types", "parser_reason", "latest_item_title"}:
            width = 34
        if name in {"endpoint_seed", "notes", "latest_item_url"}:
            width = 58
        registry.set_column(idx, idx, width)

    for c, name in enumerate(EVENT_HEADERS):
        events.write(0, c, name, header_fmt)
    event_rows: list[dict[str, str]] = []
    for result in results:
        for item in result.events:
            event_rows.append(
                {
                    "source": result.source.get("source", ""),
                    "source_type": result.source.get("source_type", ""),
                    "domain": result.source.get("domain", ""),
                    "priority": result.source.get("priority", ""),
                    "origin": result.source.get("origin", ""),
                    "item_time_utc": item.published_utc,
                    "is_relevant": str(item.is_relevant),
                    "matched_keywords": ",".join(item.matched_keywords),
                    "title": item.title,
                    "url": item.url,
                    "parser_status": result.parser_status,
                    "parser_url_used": result.parser_url_used,
                }
            )
    priority_order = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
    deduped: dict[tuple[str, str], dict[str, str]] = {}
    for row in event_rows:
        key = (row["url"].strip().lower(), row["title"].strip().lower())
        if key not in deduped:
            deduped[key] = row
            continue
        kept = deduped[key]
        row_score = (priority_order.get(row["priority"], 9), 0 if row["origin"] == "OBSERVED" else 1)
        kept_score = (priority_order.get(kept["priority"], 9), 0 if kept["origin"] == "OBSERVED" else 1)
        if row_score < kept_score:
            deduped[key] = row
    event_rows = list(deduped.values())
    event_rows.sort(key=lambda row: (row["item_time_utc"], row["source"]), reverse=True)
    for r, row in enumerate(event_rows, start=1):
        for c, name in enumerate(EVENT_HEADERS):
            events.write(r, c, row.get(name, ""), wrap if name in {"title", "url", "parser_url_used"} else None)
    events.freeze_panes(1, 0)
    events.autofilter(0, 0, max(1, len(event_rows)), len(EVENT_HEADERS) - 1)
    for idx, name in enumerate(EVENT_HEADERS):
        events.set_column(idx, idx, 22 if name not in {"title", "url", "parser_url_used"} else 70)

    counts: dict[str, int] = {}
    for result in results:
        counts[result.parser_status] = counts.get(result.parser_status, 0) + 1
    summary_rows = [
        ("local_date_window_utc", f"{iso_z(start_utc)} -> {iso_z(end_utc)}"),
        ("sources_tested", str(len(results))),
        ("event_rows_written", str(len(event_rows))),
        ("relevant_event_rows", str(sum(1 for row in event_rows if row['is_relevant'] == 'True'))),
        ("fallback_event_rows", str(sum(1 for row in event_rows if row['is_relevant'] != 'True'))),
    ] + [(f"status_{key}", str(value)) for key, value in sorted(counts.items())]
    summary.write(0, 0, "metric", header_fmt)
    summary.write(0, 1, "value", header_fmt)
    for r, (metric, value) in enumerate(summary_rows, start=1):
        summary.write(r, 0, metric)
        summary.write(r, 1, value)
    summary.set_column(0, 0, 34)
    summary.set_column(1, 1, 90)
    workbook.close()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, default=INPUT_XLSX)
    parser.add_argument("--output", type=Path, default=OUTPUT_XLSX)
    parser.add_argument("--local-date", default="2026-05-16")
    parser.add_argument("--local-utc-offset-hours", type=int, default=3)
    parser.add_argument("--max-workers", type=int, default=10)
    parser.add_argument("--timeout", type=float, default=12.0)
    parser.add_argument("--limit-sources", type=int, default=0)
    parser.add_argument("--source-regex", default="")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    sources = read_sheet(args.input, "source_registry")
    if args.source_regex:
        pattern = re.compile(args.source_regex, re.I)
        sources = [
            source
            for source in sources
            if pattern.search(" ".join(source.get(key, "") for key in ["source", "source_type", "domain", "notes", "event_types"]))
        ]
    if args.limit_sources:
        sources = sources[: args.limit_sources]

    local_day = date.fromisoformat(args.local_date)
    local_tz = timezone(timedelta(hours=args.local_utc_offset_hours))
    start_local = datetime(local_day.year, local_day.month, local_day.day, tzinfo=local_tz)
    end_local = start_local + timedelta(days=1) - timedelta(seconds=1)
    start_utc = start_local.astimezone(timezone.utc)
    end_utc = end_local.astimezone(timezone.utc)

    results: list[SourceResult] = []
    with futures.ThreadPoolExecutor(max_workers=args.max_workers) as pool:
        future_map = {pool.submit(fetch_source, source, start_utc, end_utc, args.timeout): source for source in sources}
        for future in futures.as_completed(future_map):
            try:
                results.append(future.result())
            except Exception as exc:  # noqa: BLE001
                source = future_map[future]
                results.append(
                    SourceResult(
                        source=source,
                        parser_status="failed",
                        parser_reason=f"worker_error: {type(exc).__name__}",
                        tested_at_utc=iso_z(datetime.now(timezone.utc)),
                    )
                )
    priority_order = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
    results.sort(key=lambda r: (priority_order.get(r.source.get("priority", ""), 9), r.source.get("source", "")))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    write_output(args.output, results, start_utc, end_utc)

    status_counts: dict[str, int] = {}
    for result in results:
        status_counts[result.parser_status] = status_counts.get(result.parser_status, 0) + 1
    event_count = sum(len(result.events) for result in results)
    relevant_count = sum(1 for result in results for item in result.events if item.is_relevant)
    examples = []
    for result in results:
        for item in result.events:
            examples.append(
                {
                    "source": result.source.get("source", ""),
                    "time": item.published_utc,
                    "relevant": item.is_relevant,
                    "keywords": item.matched_keywords,
                    "title": item.title,
                    "url": item.url,
                }
            )
            if len(examples) >= 12:
                break
        if len(examples) >= 12:
            break
    print(
        json.dumps(
            {
                "output": str(args.output),
                "sources_tested": len(results),
                "status_counts": status_counts,
                "event_rows": event_count,
                "relevant_event_rows": relevant_count,
                "fallback_event_rows": event_count - relevant_count,
                "examples": examples,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
