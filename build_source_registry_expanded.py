"""Build an expanded real-time source registry from the source_inventory sheet."""

from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path
import xml.etree.ElementTree as ET

import xlsxwriter

from project_paths import runtime_file


INPUT_XLSX = runtime_file("btc_events_variant_2_recommended_multihorizon_enriched_sources.xlsx")
OUTPUT_XLSX = runtime_file("btc_source_registry_expanded.xlsx")

NS = {
    "a": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
}


HEADERS = [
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
        target = None
        for sheet in wb.findall("a:sheets/a:sheet", NS):
            if sheet.attrib["name"] == sheet_name:
                rid = sheet.attrib["{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"]
                target = relmap[rid]
                break
        if target is None:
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


def observed_priority(row: dict[str, str]) -> str:
    source_type = row.get("source_type", "")
    rows = int(float(row.get("rows") or 0))
    if source_type.startswith("OFFICIAL") or rows >= 10:
        return "P0"
    if source_type in {"PRIMARY_SOCIAL_POST", "CRYPTO_MEDIA", "WIRE_OR_MAJOR_MEDIA"} or rows >= 3:
        return "P1"
    return "P2"


def observed_monitor(row: dict[str, str]) -> tuple[str, str, str, str]:
    source_type = row.get("source_type", "")
    domain = row.get("domain", "")
    sample_url = row.get("sample_url", "")
    if source_type == "OFFICIAL_MACRO_SOURCE":
        if domain == "bls.gov":
            return "official_api+rss", "api_or_rss_parser", "high", "https://api.bls.gov/publicAPI/v2/timeseries/data/ ; https://www.bls.gov/feed/"
        if domain == "federalreserve.gov":
            return "rss+html_watch", "rss_parser", "high", "https://www.federalreserve.gov/feeds/"
        if domain == "bea.gov":
            return "official_api+release_calendar", "api_parser", "high", "https://apps.bea.gov/api/"
        return "rss_or_release_calendar", "rss_parser", "medium", sample_url
    if source_type.startswith("OFFICIAL"):
        return "rss+html_watch", "rss_or_html_parser", "high", sample_url
    if source_type == "PRIMARY_SOCIAL_POST":
        return "social_api_or_browser_session", "social_parser", "medium", sample_url
    if source_type in {"WIRE_OR_MAJOR_MEDIA", "CRYPTO_MEDIA", "NEWS_SITE"}:
        return "rss+html_watch", "rss_or_html_parser", "medium", sample_url
    return "aggregator_or_rss", "rss_or_aggregator_parser", "medium", sample_url


def event_types_for(row: dict[str, str]) -> str:
    source_type = row.get("source_type", "")
    source = (row.get("source") or "").lower()
    domain = (row.get("domain") or "").lower()
    if "bls" in domain:
        return "CPI,PPI,NFP,UNEMPLOYMENT"
    if "federalreserve" in domain:
        return "FOMC,FED_SPEECH,RATES,LIQUIDITY"
    if "bea" in domain:
        return "GDP,PCE,INCOME_SPENDING"
    if "sec" in source or "sec" in domain or "state council" in source:
        return "REGULATION,ETF,ENFORCEMENT"
    if "celsius" in source or "exchange" in source_type.lower():
        return "EXCHANGE,BANKRUPTCY,WITHDRAWAL_FREEZE"
    if source_type == "PRIMARY_SOCIAL_POST":
        return "SOCIAL_POST,POLITICS,CORPORATE"
    if source_type in {"CRYPTO_MEDIA", "NEWS_ARTICLE_GDELT"}:
        return "ETF,REGULATION,EXCHANGE,HACK,LIQUIDATION_CASCADE"
    return "MACRO,REGULATION,ETF,EXCHANGE,HACK,POLITICS"


def make_observed_rows(inventory: list[dict[str, str]]) -> list[dict[str, str]]:
    rows = []
    for row in inventory:
        monitor_method, parser_mode, feasibility, endpoint = observed_monitor(row)
        rows.append(
            {
                "source": row.get("source", ""),
                "source_type": row.get("source_type", ""),
                "domain": row.get("domain", ""),
                "origin": "OBSERVED",
                "similar_to": "",
                "rows_in_events": row.get("rows", "0"),
                "priority": observed_priority(row),
                "monitor_method": monitor_method,
                "parser_mode": parser_mode,
                "realtime_feasibility": feasibility,
                "endpoint_seed": endpoint,
                "event_types": event_types_for(row),
                "notes": "From source_inventory sheet; keep as known source universe.",
            }
        )
    return rows


RECOMMENDED = [
    # Official macro and policy.
    ("U.S. Treasury Press Releases", "OFFICIAL_GOVERNMENT_SOURCE", "home.treasury.gov", "Federal Reserve; U.S. Bureau of Labor Statistics", "P0", "rss+html_watch", "rss_or_html_parser", "high", "https://home.treasury.gov/news/press-releases", "TREASURY,SANCTIONS,MARKET_STRUCTURE", "Treasury/OFAC actions can hit crypto venues, mixers, stablecoins and geopolitical risk."),
    ("OFAC Recent Actions", "OFFICIAL_GOVERNMENT_SOURCE", "ofac.treasury.gov", "U.S. Treasury Press Releases", "P0", "rss+html_watch", "rss_or_html_parser", "high", "https://ofac.treasury.gov/recent-actions", "SANCTIONS,REGULATION,GEOPOLITICS", "High-priority primary source for sanctions against exchanges, mixers and wallets."),
    ("U.S. SEC Press Releases", "OFFICIAL_REGULATOR_SOURCE", "sec.gov", "CoinDesk; SEC-related GDELT sources", "P0", "rss+html_watch", "rss_or_html_parser", "high", "https://www.sec.gov/newsroom/press-releases", "REGULATION,ETF,ENFORCEMENT", "Primary source for ETF approvals/rejections and crypto enforcement."),
    ("U.S. SEC Litigation Releases", "OFFICIAL_REGULATOR_SOURCE", "sec.gov", "U.S. SEC Press Releases", "P0", "rss+html_watch", "rss_or_html_parser", "high", "https://www.sec.gov/newsroom/litigation-releases", "REGULATION,COURT,ENFORCEMENT", "Useful for lawsuits that later hit exchange tokens and crypto market sentiment."),
    ("SEC EDGAR Current Events", "OFFICIAL_FILING_SOURCE", "sec.gov", "Tesla SEC Form 10-K", "P0", "sec_rss_or_edgar_api", "filing_parser", "high", "https://www.sec.gov/edgar/sec-api-documentation", "ETF,CORPORATE_TREASURY,FILING", "Track 8-K/10-K/S-1/19b-4 filings for BTC treasury and ETF events."),
    ("CFTC Press Releases", "OFFICIAL_REGULATOR_SOURCE", "cftc.gov", "SEC/CFTC regulation sources", "P0", "rss+html_watch", "rss_or_html_parser", "high", "https://www.cftc.gov/PressRoom/PressReleases", "REGULATION,ENFORCEMENT,DERIVATIVES", "Crypto derivatives enforcement and exchange actions."),
    ("U.S. DOJ Cryptocurrency Enforcement", "OFFICIAL_GOVERNMENT_SOURCE", "justice.gov", "SEC/CFTC regulation sources", "P1", "rss+html_watch", "rss_or_html_parser", "medium", "https://www.justice.gov/news", "ENFORCEMENT,HACK,EXCHANGE", "Filter DOJ releases by crypto, bitcoin, sanctions, laundering."),
    ("White House Briefing Room", "OFFICIAL_GOVERNMENT_SOURCE", "whitehouse.gov", "Trump/Politics events", "P1", "rss+html_watch", "rss_or_html_parser", "medium", "https://www.whitehouse.gov/briefing-room/", "POLITICS,EXECUTIVE_ORDER,REGULATION", "Policy statements and executive orders affecting crypto."),
    ("U.S. Census Bureau Releases", "OFFICIAL_MACRO_SOURCE", "census.gov", "BLS; BEA", "P1", "official_api+release_calendar", "api_or_html_parser", "high", "https://www.census.gov/economic-indicators/", "RETAIL_SALES,DURABLE_GOODS,HOUSING", "Macro impulse sources that can move BTC through rates/DXY."),
    ("U.S. BEA API", "OFFICIAL_MACRO_SOURCE", "bea.gov", "Bureau of Economics Analysis", "P0", "official_api", "api_parser", "high", "https://apps.bea.gov/api/", "GDP,PCE,INCOME_SPENDING", "More reliable than scraping BEA pages."),
    ("FOMC Calendar and Statements", "OFFICIAL_MACRO_SOURCE", "federalreserve.gov", "Federal Reserve", "P0", "rss+scheduled_fetch", "rss_or_html_parser", "high", "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm", "FOMC,RATES,DOT_PLOT", "Use scheduled polling around statement/minutes release times."),
    ("BLS RSS/API", "OFFICIAL_MACRO_SOURCE", "bls.gov", "U.S. Bureau of Labor Statistics", "P0", "official_api+rss", "api_or_rss_parser", "high", "https://www.bls.gov/feed/", "CPI,PPI,NFP,JOLTS", "Use exact release calendar time; LLM only interprets surprise/context."),
    # Exchanges and official crypto companies.
    ("Binance Announcements", "OFFICIAL_EXCHANGE_SOURCE", "binance.com", "Binance/FTX/Bybit exchange events", "P0", "rss_or_html_watch", "html_parser", "medium", "https://www.binance.com/en/support/announcement", "EXCHANGE,LISTING,DELISTING,REGULATION", "Critical for exchange outages, listings, delistings and regional restrictions."),
    ("Binance Blog", "OFFICIAL_EXCHANGE_SOURCE", "binance.com", "Binance Announcements", "P1", "rss_or_html_watch", "html_parser", "medium", "https://www.binance.com/en/blog", "EXCHANGE,REGULATION,PROOF_OF_RESERVES", "Secondary official Binance communications."),
    ("Coinbase Blog", "OFFICIAL_EXCHANGE_SOURCE", "coinbase.com", "CoinDesk; CBS/AP FTX coverage", "P0", "rss+html_watch", "rss_or_html_parser", "high", "https://www.coinbase.com/blog", "EXCHANGE,REGULATION,LISTING", "Major U.S. exchange; often primary for SEC/litigation reactions."),
    ("Coinbase Status", "OFFICIAL_STATUS_SOURCE", "coinbase.com", "Coinbase Blog", "P1", "status_page", "status_parser", "high", "https://status.coinbase.com/", "EXCHANGE_OUTAGE,MARKET_ACCESS", "Useful during volatility when outages affect market structure."),
    ("Kraken Blog", "OFFICIAL_EXCHANGE_SOURCE", "kraken.com", "Coinbase Blog", "P1", "rss+html_watch", "rss_or_html_parser", "high", "https://blog.kraken.com/", "EXCHANGE,REGULATION,LISTING", "Good official exchange communication source."),
    ("Bybit Announcements", "OFFICIAL_EXCHANGE_SOURCE", "bybit.com", "Bybit hack event", "P0", "rss_or_html_watch", "html_parser", "medium", "https://announcements.bybit.com/", "EXCHANGE,HACK,OUTAGE,PROOF_OF_RESERVES", "Needed as primary source for future Bybit incidents."),
    ("OKX Announcements", "OFFICIAL_EXCHANGE_SOURCE", "okx.com", "Binance Announcements", "P1", "rss_or_html_watch", "html_parser", "medium", "https://www.okx.com/help/section/announcements-latest-announcements", "EXCHANGE,LISTING,REGULATION", "Large exchange, useful for restrictions/listing news."),
    ("Bitfinex Blog", "OFFICIAL_EXCHANGE_SOURCE", "bitfinex.com", "Exchange events", "P2", "rss_or_html_watch", "rss_or_html_parser", "medium", "https://blog.bitfinex.com/", "EXCHANGE,MARKET_STRUCTURE", "Related to Tether ecosystem and exchange liquidity."),
    ("Tether News", "OFFICIAL_STABLECOIN_SOURCE", "tether.to", "Stablecoin/market stress events", "P0", "rss_or_html_watch", "html_parser", "medium", "https://tether.to/en/news/", "STABLECOIN,RESERVES,REGULATION", "USDT news can move BTC liquidity/risk."),
    ("Circle Pressroom", "OFFICIAL_STABLECOIN_SOURCE", "circle.com", "Stablecoin/market stress events", "P1", "rss_or_html_watch", "html_parser", "medium", "https://www.circle.com/pressroom", "STABLECOIN,REGULATION,RESERVES", "USDC and stablecoin regulation source."),
    ("MicroStrategy Press Releases", "OFFICIAL_COMPANY_SOURCE", "microstrategy.com", "Corporate BTC treasury events", "P1", "rss+html_watch", "rss_or_html_parser", "medium", "https://www.microstrategy.com/press", "CORPORATE_TREASURY,BTC_PURCHASE", "Large BTC treasury announcements."),
    # Crypto-native media similar to observed crypto media/GDELT sources.
    ("The Block", "CRYPTO_MEDIA", "theblock.co", "CoinDesk; Cointelegraph", "P0", "rss+html_watch", "rss_or_html_parser", "medium", "https://www.theblock.co/latest", "REGULATION,ETF,EXCHANGE,HACK,MARKET_STRUCTURE", "High signal crypto-native outlet."),
    ("Decrypt", "CRYPTO_MEDIA", "decrypt.co", "CoinDesk; Cointelegraph", "P1", "rss+html_watch", "rss_or_html_parser", "medium", "https://decrypt.co/news", "REGULATION,ETF,EXCHANGE,HACK,SOCIAL_POST", "Broad crypto news, usually faster than general media."),
    ("Blockworks", "CRYPTO_MEDIA", "blockworks.co", "CoinDesk; Cointelegraph", "P1", "rss+html_watch", "rss_or_html_parser", "medium", "https://blockworks.co/news", "ETF,REGULATION,MARKET_STRUCTURE", "Good for ETF, market structure and institutional crypto."),
    ("Bitcoin Magazine", "CRYPTO_MEDIA", "bitcoinmagazine.com", "CoinDesk; Bitcoin.com", "P1", "rss+html_watch", "rss_or_html_parser", "medium", "https://bitcoinmagazine.com/", "BITCOIN_SPECIFIC,REGULATION,POLITICS", "BTC-specific narrative source."),
    ("CryptoSlate", "CRYPTO_MEDIA", "cryptoslate.com", "Cointelegraph; Fxstreet", "P2", "rss+html_watch", "rss_or_html_parser", "medium", "https://cryptoslate.com/news/", "REGULATION,EXCHANGE,HACK", "Useful supplementary source."),
    ("Protos", "CRYPTO_MEDIA", "protos.com", "Forbes; regulation sources", "P2", "rss+html_watch", "rss_or_html_parser", "medium", "https://protos.com/", "FRAUD,REGULATION,EXCHANGE,HACK", "Investigative crypto outlet."),
    ("DL News", "CRYPTO_MEDIA", "dlnews.com", "CoinDesk; The Block", "P2", "rss+html_watch", "rss_or_html_parser", "medium", "https://www.dlnews.com/", "REGULATION,MARKET_STRUCTURE,EXCHANGE", "Supplementary crypto reporting."),
    ("Crypto Briefing", "CRYPTO_MEDIA", "cryptobriefing.com", "Cointelegraph; CryptoSlate", "P2", "rss+html_watch", "rss_or_html_parser", "medium", "https://cryptobriefing.com/news/", "REGULATION,EXCHANGE,MARKET", "Supplementary crypto outlet."),
    # Wires and major media.
    ("Reuters Crypto", "WIRE_OR_MAJOR_MEDIA", "reuters.com", "Reuters via Euronews; CNBC", "P0", "rss+html_watch", "rss_or_html_parser", "medium", "https://www.reuters.com/technology/", "REGULATION,EXCHANGE,MACRO,POLITICS", "High credibility; often not primary but strong validation."),
    ("Reuters Markets", "GLOBAL_MACRO_MARKETS_NEWS", "reuters.com", "Reuters Crypto; CNBC", "P0", "rss+html_watch", "rss_or_html_parser", "medium", "https://www.reuters.com/markets/", "MACRO,RISK_OFF,FX,RATES,EQUITIES,COMMODITIES", "Global macro/risk source; useful for BTC beta moves via rates, DXY, equities, geopolitics."),
    ("Bloomberg Crypto", "WIRE_OR_MAJOR_MEDIA", "bloomberg.com", "CNBC; Reuters", "P0", "paid_feed_or_html_watch", "vendor_or_html_parser", "low_without_subscription", "https://www.bloomberg.com/crypto", "MACRO,ETF,EXCHANGE,REGULATION", "Great source but paywall/vendor access likely needed."),
    ("Bloomberg Markets", "GLOBAL_MACRO_MARKETS_NEWS", "bloomberg.com", "Bloomberg Crypto; CNBC", "P0", "paid_feed_or_html_watch", "vendor_or_html_parser", "low_without_subscription", "https://www.bloomberg.com/markets", "MACRO,RATES,FX,RISK_OFF,GEOPOLITICS", "Excellent macro feed, but realistic realtime use needs subscription/vendor feed."),
    ("Wall Street Journal Markets", "WIRE_OR_MAJOR_MEDIA", "wsj.com", "Marketwatch; CNBC", "P1", "paid_feed_or_html_watch", "vendor_or_html_parser", "low_without_subscription", "https://www.wsj.com/finance", "MACRO,REGULATION,EXCHANGE", "High quality but paywalled."),
    ("CNBC Markets", "GLOBAL_MACRO_MARKETS_NEWS", "cnbc.com", "CNBC", "P0", "rss+html_watch", "rss_or_html_parser", "medium", "https://www.cnbc.com/markets/", "MACRO,RATES,EQUITIES,FX,RISK_OFF,POLITICS", "CNBC-like global market feed; good realtime RSS coverage."),
    ("CNBC Economy", "GLOBAL_MACRO_MARKETS_NEWS", "cnbc.com", "CNBC Markets", "P0", "rss+html_watch", "rss_or_html_parser", "medium", "https://www.cnbc.com/economy/", "MACRO,FED,INFLATION,JOBS,POLITICS", "Macro headlines that can affect BTC through rates and risk appetite."),
    ("Financial Times Digital Assets", "WIRE_OR_MAJOR_MEDIA", "ft.com", "Guardian; Reuters", "P1", "paid_feed_or_html_watch", "vendor_or_html_parser", "low_without_subscription", "https://www.ft.com/cryptocurrencies", "REGULATION,ETF,EXCHANGE,MACRO", "Good institutional coverage; paywall likely."),
    ("Financial Times Markets", "GLOBAL_MACRO_MARKETS_NEWS", "ft.com", "Financial Times Digital Assets; Reuters", "P1", "paid_feed_or_html_watch", "vendor_or_html_parser", "low_without_subscription", "https://www.ft.com/markets", "MACRO,RATES,FX,EQUITIES,GEOPOLITICS", "High-quality global markets source, but paywall/vendor dependency."),
    ("AP Business", "WIRE_OR_MAJOR_MEDIA", "apnews.com", "CBS / AP", "P1", "rss+html_watch", "rss_or_html_parser", "medium", "https://apnews.com/hub/business", "MACRO,REGULATION,EXCHANGE,POLITICS", "Wire-quality secondary validation."),
    ("BBC Business", "GLOBAL_MACRO_MARKETS_NEWS", "bbc.com", "Guardian; CNBC", "P1", "rss+html_watch", "rss_or_html_parser", "high", "https://www.bbc.com/news/business", "MACRO,GEOPOLITICS,ENERGY,BANKING", "Global business/macro source with accessible RSS/HTML."),
    ("Nikkei Asia Economy", "GLOBAL_MACRO_MARKETS_NEWS", "asia.nikkei.com", "Reuters Markets; Bloomberg Markets", "P1", "rss+html_watch", "rss_or_html_parser", "medium", "https://asia.nikkei.com/Economy", "ASIA_MACRO,BOJ,PBOC,GEOPOLITICS,RISK_OFF", "Important Asia macro/risk source for overnight BTC moves."),
    ("South China Morning Post Business", "GLOBAL_MACRO_MARKETS_NEWS", "scmp.com", "Nikkei Asia Economy; China sources", "P1", "rss+html_watch", "rss_or_html_parser", "medium", "https://www.scmp.com/business", "CHINA,ASIA_MACRO,GEOPOLITICS,REGULATION", "China/HK business and policy feed; use as secondary unless official source exists."),
    ("Axios Markets", "GLOBAL_MACRO_MARKETS_NEWS", "axios.com", "CNBC Markets; Reuters Markets", "P2", "rss+html_watch", "rss_or_html_parser", "medium", "https://www.axios.com/markets", "MACRO,RATES,POLITICS,RISK_OFF", "Fast readable macro/markets digest; secondary source."),
    ("Semafor Business", "GLOBAL_MACRO_MARKETS_NEWS", "semafor.com", "Axios Markets; CNBC Markets", "P2", "rss+html_watch", "rss_or_html_parser", "medium", "https://www.semafor.com/business", "MACRO,POLITICS,MARKETS", "Useful global business/politics secondary source."),
    ("Barron's Markets", "GLOBAL_MACRO_MARKETS_NEWS", "barrons.com", "Marketwatch; Wall Street Journal Markets", "P2", "paid_feed_or_html_watch", "vendor_or_html_parser", "low_without_subscription", "https://www.barrons.com/market-data", "MACRO,EQUITIES,RATES,CRYPTO_EQUITIES", "Good markets coverage but likely paywalled."),
    ("Fortune Crypto", "GLOBAL_MACRO_MARKETS_NEWS", "fortune.com", "CNBC; Forbes", "P2", "rss+html_watch", "rss_or_html_parser", "medium", "https://fortune.com/crypto/", "CRYPTO,MARKETS,REGULATION,CORPORATE", "Mainstream business crypto coverage."),
    ("Business Insider Markets", "GLOBAL_MACRO_MARKETS_NEWS", "businessinsider.com", "Marketwatch; CNBC", "P2", "rss+html_watch", "rss_or_html_parser", "medium", "https://markets.businessinsider.com/news", "MACRO,MARKETS,CRYPTO,FX", "Broad market news; use as secondary validation."),
    ("MarketWatch Markets", "GLOBAL_MACRO_MARKETS_NEWS", "marketwatch.com", "Marketwatch; CNBC", "P1", "rss+html_watch", "rss_or_html_parser", "medium", "https://www.marketwatch.com/markets", "MACRO,RATES,EQUITIES,CRYPTO", "Mainstream market feed; already observed domain, add market endpoint."),
    ("ForexLive", "GLOBAL_MACRO_MARKETS_NEWS", "forexlive.com", "Fxstreet; Investing.com", "P1", "rss+html_watch", "rss_or_html_parser", "high", "https://www.forexlive.com/", "MACRO,FX,RATES,FED,RISK_OFF,CRYPTO", "Fast macro/FX headlines; useful for BTC via USD/rates."),
    ("DailyFX Market News", "GLOBAL_MACRO_MARKETS_NEWS", "dailyfx.com", "Fxstreet; ForexLive", "P2", "rss+html_watch", "rss_or_html_parser", "medium", "https://www.dailyfx.com/market-news", "MACRO,FX,RATES,RISK_OFF", "FX/macro source for USD/risk sentiment."),
    ("Investopedia Markets", "GLOBAL_MACRO_MARKETS_NEWS", "investopedia.com", "CNBC; Marketwatch", "P2", "rss+html_watch", "rss_or_html_parser", "medium", "https://www.investopedia.com/markets-news-4427704", "MACRO,MARKETS,CRYPTO,REGULATION", "Secondary educational/news source; useful for validation, not primary."),
    ("Kobeissi Letter X", "PRIMARY_SOCIAL_POST", "x.com", "CNBC Markets; Reuters Markets", "P2", "x_api_or_browser_session", "social_parser", "medium_requires_api", "https://x.com/KobeissiLetter", "MACRO,RATES,RISK_OFF,MARKET_STRESS", "Fast macro-market commentary; useful as alert, not primary source."),
    ("European Central Bank Press", "OFFICIAL_MACRO_SOURCE", "ecb.europa.eu", "Federal Reserve", "P1", "rss+html_watch", "rss_or_html_parser", "high", "https://www.ecb.europa.eu/press/html/index.en.html", "ECB,RATES,EUR,LIQUIDITY", "ECB rate/liquidity headlines can move global risk and BTC."),
    ("Bank of Japan Announcements", "OFFICIAL_MACRO_SOURCE", "boj.or.jp", "Nikkei Asia Economy", "P1", "rss+html_watch", "rss_or_html_parser", "medium", "https://www.boj.or.jp/en/announcements/index.htm", "BOJ,RATES,JPY,CARRY_TRADE,RISK_OFF", "Important for yen carry/risk-off episodes."),
    ("People's Bank of China News", "OFFICIAL_MACRO_SOURCE", "pbc.gov.cn", "PRC State Council Financial Stability and Development Committee", "P1", "rss+html_watch", "rss_or_html_parser", "medium", "http://www.pbc.gov.cn/en/3688110/3688172/index.html", "PBOC,CHINA,LIQUIDITY,REGULATION", "Primary China monetary/regulatory source; may require custom HTML parser."),
    ("IMF News", "OFFICIAL_GLOBAL_INSTITUTION", "imf.org", "Reuters Markets", "P2", "rss+html_watch", "rss_or_html_parser", "high", "https://www.imf.org/en/News", "MACRO,GLOBAL_RISK,DEBT,FX", "Global macro risk source; slower but high credibility."),
    ("BIS Press Releases", "OFFICIAL_GLOBAL_INSTITUTION", "bis.org", "IMF News; Central bank sources", "P2", "rss+html_watch", "rss_or_html_parser", "high", "https://www.bis.org/press/", "CENTRAL_BANKS,LIQUIDITY,REGULATION", "Central bank coordination/regulation source."),
    ("Yahoo Finance Crypto", "NEWS_SITE", "finance.yahoo.com", "Marketwatch; CNBC", "P1", "rss+html_watch", "rss_or_html_parser", "medium", "https://finance.yahoo.com/topic/crypto/", "MARKET,ETF,EXCHANGE,REGULATION", "Often republishes Reuters/AP plus market news."),
    ("Investing.com Crypto", "NEWS_SITE", "investing.com", "Fxstreet; Marketwatch", "P2", "rss+html_watch", "rss_or_html_parser", "medium", "https://www.investing.com/news/cryptocurrency-news", "MARKET,MACRO,CRYPTO", "Useful broad market source; lower primary-source weight."),
    # Social and fast primary signals.
    ("Donald Trump Truth Social", "PRIMARY_SOCIAL_POST", "truthsocial.com", "Trump/Politics events", "P0", "browser_session_or_partner_feed", "social_parser", "medium_requires_login", "https://truthsocial.com/@realDonaldTrump", "POLITICS,TARIFFS,RISK_OFF,SOCIAL_POST", "Requires local login/browser or approved data provider."),
    ("Donald Trump X", "PRIMARY_SOCIAL_POST", "x.com", "Trump/Politics events", "P0", "x_api_or_browser_session", "social_parser", "medium_requires_api", "https://x.com/realDonaldTrump", "POLITICS,TARIFFS,RISK_OFF,SOCIAL_POST", "Use only official API or logged-in browser; avoid brittle scraping."),
    ("Elon Musk X", "PRIMARY_SOCIAL_POST", "x.com", "Elon Musk on X", "P0", "x_api_or_browser_session", "social_parser", "medium_requires_api", "https://x.com/elonmusk", "SOCIAL_POST,CORPORATE,BITCOIN_SENTIMENT", "Historically high BTC impact; exact timestamp matters."),
    ("SEC X", "PRIMARY_SOCIAL_POST", "x.com", "U.S. SEC Press Releases", "P1", "x_api_or_browser_session", "social_parser", "medium_requires_api", "https://x.com/SECGov", "REGULATION,ETF,ENFORCEMENT", "Useful for fast alert, but official SEC page should remain source of truth."),
    ("Federal Reserve X", "PRIMARY_SOCIAL_POST", "x.com", "Federal Reserve", "P1", "x_api_or_browser_session", "social_parser", "medium_requires_api", "https://x.com/federalreserve", "FOMC,FED_SPEECH", "Fast notification only; source of truth is Fed site/RSS."),
    ("Binance X", "PRIMARY_SOCIAL_POST", "x.com", "Binance Announcements", "P1", "x_api_or_browser_session", "social_parser", "medium_requires_api", "https://x.com/binance", "EXCHANGE,OUTAGE,REGULATION", "Fast exchange signal; verify against official announcements."),
    ("Bybit X", "PRIMARY_SOCIAL_POST", "x.com", "Bybit Announcements", "P1", "x_api_or_browser_session", "social_parser", "medium_requires_api", "https://x.com/Bybit_Official", "EXCHANGE,HACK,OUTAGE", "Fast incident signal; verify against announcements/status."),
    ("Michael Saylor X", "PRIMARY_SOCIAL_POST", "x.com", "MicroStrategy Press Releases", "P2", "x_api_or_browser_session", "social_parser", "medium_requires_api", "https://x.com/saylor", "CORPORATE_TREASURY,BTC_SENTIMENT", "Useful but not enough as trade source without filing/press release."),
    # Discovery aggregators, not final source of truth.
    ("GDELT DOC 2.0", "AGGREGATOR_API", "gdeltproject.org", "GDELT local cache", "P1", "aggregator_api", "api_parser", "medium_rate_limited", "https://api.gdeltproject.org/api/v2/doc/doc", "DISCOVERY,NEWS_SEARCH,VALIDATION", "Use for discovery/backfill; final source should be original article/official page."),
    ("CryptoPanic", "AGGREGATOR_API", "cryptopanic.com", "Crypto media sources", "P1", "aggregator_api", "api_parser", "medium_requires_key", "https://cryptopanic.com/developers/api/", "DISCOVERY,CRYPTO_NEWS,SENTIMENT", "Good crypto news discovery queue; validate primary URLs."),
    ("RSSHub", "AGGREGATOR_TOOL", "rsshub.app", "Sources without RSS", "P2", "self_hosted_rss_proxy", "rss_parser", "medium_self_hosted", "https://docs.rsshub.app/", "RSS_BRIDGE", "Only if direct RSS/API is unavailable; self-host for reliability."),
    ("CourtListener RECAP", "LEGAL_DATA_SOURCE", "courtlistener.com", "SEC Litigation Releases", "P2", "api", "api_parser", "medium", "https://www.courtlistener.com/help/api/", "COURT,BANKRUPTCY,LITIGATION", "Useful for court filings around SEC, FTX, Celsius, bankruptcies."),
]


def make_recommended_rows(observed_domains: set[str]) -> list[dict[str, str]]:
    rows = []
    for item in RECOMMENDED:
        (
            source,
            source_type,
            domain,
            similar_to,
            priority,
            monitor_method,
            parser_mode,
            feasibility,
            endpoint,
            event_types,
            notes,
        ) = item
        if domain in observed_domains and source_type not in {"AGGREGATOR_API", "AGGREGATOR_TOOL"}:
            notes = f"Recommended variant/endpoint; domain already observed. {notes}"
        rows.append(
            {
                "source": source,
                "source_type": source_type,
                "domain": domain,
                "origin": "RECOMMENDED_SIMILAR",
                "similar_to": similar_to,
                "rows_in_events": "0",
                "priority": priority,
                "monitor_method": monitor_method,
                "parser_mode": parser_mode,
                "realtime_feasibility": feasibility,
                "endpoint_seed": endpoint,
                "event_types": event_types,
                "notes": notes,
            }
        )
    return rows


def write_xlsx(path: Path, rows: list[dict[str, str]], summary: list[dict[str, str]]) -> None:
    workbook = xlsxwriter.Workbook(str(path))
    ws = workbook.add_worksheet("source_registry")
    sm = workbook.add_worksheet("summary")
    header_fmt = workbook.add_format({"bold": True, "bg_color": "#E8EEF7", "border": 1})
    wrap = workbook.add_format({"text_wrap": True, "valign": "top"})
    int_fmt = workbook.add_format({"num_format": "0"})

    for c, name in enumerate(HEADERS):
        ws.write(0, c, name, header_fmt)
    for r, row in enumerate(rows, start=1):
        for c, name in enumerate(HEADERS):
            value = row.get(name, "")
            fmt = wrap if name in {"endpoint_seed", "notes", "event_types", "similar_to"} else None
            if name == "rows_in_events":
                try:
                    ws.write_number(r, c, int(float(value)), int_fmt)
                    continue
                except ValueError:
                    pass
            ws.write(r, c, value, fmt)
    ws.freeze_panes(1, 0)
    ws.autofilter(0, 0, len(rows), len(HEADERS) - 1)
    widths = {
        "source": 34,
        "source_type": 28,
        "domain": 24,
        "origin": 20,
        "similar_to": 38,
        "rows_in_events": 14,
        "priority": 10,
        "monitor_method": 26,
        "parser_mode": 24,
        "realtime_feasibility": 24,
        "endpoint_seed": 62,
        "event_types": 38,
        "notes": 72,
    }
    for idx, name in enumerate(HEADERS):
        ws.set_column(idx, idx, widths.get(name, 18))

    summary_headers = ["metric", "value"]
    for c, name in enumerate(summary_headers):
        sm.write(0, c, name, header_fmt)
    for r, item in enumerate(summary, start=1):
        sm.write(r, 0, item["metric"])
        sm.write(r, 1, item["value"])
    sm.set_column(0, 0, 34)
    sm.set_column(1, 1, 80)
    workbook.close()


def sort_key(row: dict[str, str]) -> tuple[int, int, str]:
    priority_order = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
    origin_order = {"OBSERVED": 0, "RECOMMENDED_SIMILAR": 1}
    return (priority_order.get(row["priority"], 9), origin_order.get(row["origin"], 9), row["source"].lower())


def main() -> None:
    inventory = read_sheet(INPUT_XLSX, "source_inventory")
    observed_rows = make_observed_rows(inventory)
    observed_domains = {row.get("domain", "").lower() for row in inventory if row.get("domain")}
    recommended_rows = make_recommended_rows(observed_domains)

    by_key: dict[tuple[str, str], dict[str, str]] = {}
    for row in observed_rows + recommended_rows:
        key = (row["source"].lower(), row["domain"].lower())
        if key not in by_key:
            by_key[key] = row
    rows = sorted(by_key.values(), key=sort_key)
    observed_count = sum(1 for row in rows if row["origin"] == "OBSERVED")
    recommended_count = sum(1 for row in rows if row["origin"] == "RECOMMENDED_SIMILAR")

    summary = [
        {"metric": "input", "value": str(INPUT_XLSX)},
        {"metric": "observed_sources_after_dedupe", "value": str(observed_count)},
        {"metric": "recommended_sources_added_after_dedupe", "value": str(recommended_count)},
        {"metric": "total_registry_sources", "value": str(len(rows))},
        {"metric": "architecture", "value": "Use deterministic collectors/parsers for real-time ingestion; use LLM/agent after ingestion for event normalization, dedupe, causal interpretation and signal scoring."},
        {"metric": "do_not_touch", "value": "Events Excel without NewsAPI was not modified."},
    ]
    OUTPUT_XLSX.parent.mkdir(parents=True, exist_ok=True)
    write_xlsx(OUTPUT_XLSX, rows, summary)
    print(json.dumps({"output": str(OUTPUT_XLSX), "rows": len(rows), "observed": observed_count, "recommended": recommended_count}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
