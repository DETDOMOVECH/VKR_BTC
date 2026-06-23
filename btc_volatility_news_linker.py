"""Link Binance BTC volatility events to nearby news articles.

This is a first-pass linker for the market-first workflow:
  1. read two-hour BTCUSDT volatility events;
  2. search GDELT DOC around each UTC event time;
  3. keep only reasonably relevant news candidates;
  4. export one clean Excel table for manual review.

The final workbook intentionally avoids noisy debug sheets and flags. Every
input event remains in the output; rows without a good match get event=UNKNOWN.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import pandas as pd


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


CANDLE_COLUMNS = candle_output_columns()


GDELT_DOC_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
USER_AGENT = "BTC volatility news research"

OUTPUT_COLUMNS = [
    "rank",
    "entry_time_utc",
    "signal",
    "move_pct",
    "entry_price",
    "window_low",
    "window_high",
    "price_4h",
    "price_12h",
    "change_4h_pct",
    "change_12h_pct",
    *CANDLE_COLUMNS,
    "event",
    "event_type",
    "source",
    "source_type",
    "news_time_utc",
    "source_url",
]

SOURCE_KIND_DOMAINS = {
    "PRIMARY": [
        "sec.gov",
        "federalreserve.gov",
        "whitehouse.gov",
        "justice.gov",
        "cftc.gov",
        "treasury.gov",
        "fincen.gov",
        "courtlistener.com",
        "binance.com",
        "coinbase.com",
        "kraken.com",
        "tether.to",
        "microstrategy.com",
        "tesla.com",
        "ark-invest.com",
        "truthsocial.com",
        "twitter.com",
        "x.com",
    ],
    "WIRE_OR_MAJOR_MEDIA": [
        "reuters.com",
        "apnews.com",
        "bloomberg.com",
        "wsj.com",
        "ft.com",
        "cnbc.com",
        "marketwatch.com",
        "barrons.com",
        "finance.yahoo.com",
        "cnn.com",
        "nytimes.com",
        "washingtonpost.com",
        "theguardian.com",
    ],
    "CRYPTO_MEDIA": [
        "coindesk.com",
        "cointelegraph.com",
        "theblock.co",
        "decrypt.co",
        "bitcoinmagazine.com",
        "cryptoslate.com",
        "beincrypto.com",
        "newsbtc.com",
        "u.today",
    ],
}

TYPE_KEYWORDS = {
    "ETF": ["etf", "spot bitcoin", "bitcoin trust", "etp"],
    "REGULATION": ["sec", "cftc", "regulat", "lawsuit", "sues", "charges", "ban", "court", "judge"],
    "MACRO": ["fed", "fomc", "powell", "inflation", "cpi", "rates", "yields", "dollar", "jobs report"],
    "SOCIAL_POST": ["musk", "tweet", "twitter", "x post", "truth social", "trump"],
    "EXCHANGE": ["binance", "coinbase", "kraken", "exchange", "withdrawals", "outage"],
    "HACK": ["hack", "exploit", "stolen", "breach"],
    "BANKRUPTCY": ["bankrupt", "insolv", "collapse", "chapter 11", "ftx", "celsius", "terra", "luna"],
    "WAR_GEOPOLITICS": ["war", "russia", "ukraine", "china", "tariff", "sanction"],
    "STABLECOIN": ["stablecoin", "tether", "usdt", "usdc", "ust"],
    "LIQUIDATION_CASCADE": ["liquidation", "liquidations", "leverage", "margin call", "selloff"],
}

CRYPTO_TERMS = [
    "bitcoin",
    "btc",
    "crypto",
    "cryptocurrency",
    "digital asset",
]

SHORT_TERMS = [
    "falls",
    "fall",
    "drops",
    "drop",
    "plunge",
    "plunges",
    "crash",
    "crashes",
    "selloff",
    "sell-off",
    "liquidation",
    "liquidations",
    "ban",
    "crackdown",
    "hack",
]

BULLISH_TERMS = [
    "rises",
    "rise",
    "jumps",
    "jump",
    "surges",
    "surge",
    "rally",
    "rebounds",
    "soars",
    "approval",
    "approves",
    "adopts",
]

MANUAL_LINKS = {
    "2021-01-29T08:00:00Z": {
        "event": "Elon Musk added #bitcoin to his Twitter bio, triggering a BTC spike",
        "event_type": "SOCIAL_POST",
        "source": "CNBC",
        "source_type": "NEWS_SITE",
        "news_time_utc": "2021-01-29T10:20:00Z",
        "source_url": "https://www.cnbc.com/2021/01/29/bitcoin-spikes-20percent-after-elon-musk-adds-bitcoin-to-his-twitter-bio.html",
    },
    "2021-02-08T12:00:00Z": {
        "event": "Tesla disclosed a $1.5B bitcoin purchase and plans to accept BTC payments",
        "event_type": "CORPORATE_TREASURY",
        "source": "SEC",
        "source_type": "PRIMARY",
        "news_time_utc": "2021-02-08T00:00:00Z",
        "source_url": "https://www.sec.gov/Archives/edgar/data/1318605/000156459021004599/tsla-10k_20201231.htm",
    },
    "2021-05-12T23:00:00Z": {
        "event": "Elon Musk said Tesla suspended vehicle purchases using bitcoin",
        "event_type": "SOCIAL_POST",
        "source": "X / Twitter",
        "source_type": "PRIMARY_SOCIAL",
        "news_time_utc": "2021-05-12T22:06:00Z",
        "source_url": "https://twitter.com/elonmusk/status/1392602041025843203",
    },
    "2021-05-19T10:00:00Z": {
        "event": "China crypto restrictions and broad deleveraging accelerated BTC selloff",
        "event_type": "REGULATION",
        "source": "Guardian",
        "source_type": "NEWS_SITE",
        "news_time_utc": "2021-05-19T15:46:00Z",
        "source_url": "https://www.theguardian.com/technology/2021/may/19/bitcoin-falls-30-after-china-crackdown",
    },
    "2021-05-19T12:00:00Z": {
        "event": "China crypto restrictions and broad deleveraging accelerated BTC selloff",
        "event_type": "REGULATION",
        "source": "Guardian",
        "source_type": "NEWS_SITE",
        "news_time_utc": "2021-05-19T15:46:00Z",
        "source_url": "https://www.theguardian.com/technology/2021/may/19/bitcoin-falls-30-after-china-crackdown",
    },
    "2021-05-19T23:00:00Z": {
        "event": "China crypto restrictions and broad deleveraging accelerated BTC selloff",
        "event_type": "REGULATION",
        "source": "Guardian",
        "source_type": "NEWS_SITE",
        "news_time_utc": "2021-05-19T15:46:00Z",
        "source_url": "https://www.theguardian.com/technology/2021/may/19/bitcoin-falls-30-after-china-crackdown",
    },
    "2021-04-18T02:00:00Z": {
        "event": "Xinjiang power outage cut Bitcoin hashrate and helped trigger a liquidation cascade",
        "event_type": "LIQUIDATION_CASCADE",
        "source": "Forbes",
        "source_type": "NEWS_SITE",
        "news_time_utc": "2021-04-18T14:03:00Z",
        "source_url": "https://www.forbes.com/sites/jonathanponciano/2021/04/18/crypto-flash-crash-wiped-out-300-billion-in-less-than-24-hours-spurring-massive-bitcoin-liquidations/",
    },
    "2021-09-07T14:00:00Z": {
        "event": "El Salvador bitcoin legal tender launch coincided with wallet glitches and BTC selloff",
        "event_type": "ADOPTION",
        "source": "CNBC",
        "source_type": "NEWS_SITE",
        "news_time_utc": "2021-09-07T14:22:00Z",
        "source_url": "https://www.cnbc.com/2021/09/07/bitcoin-retreats-from-the-highest-level-since-may-as-el-salvador-adopts-it-as-legal-tender.html",
    },
    "2021-12-04T04:00:00Z": {
        "event": "Bitcoin flash crash with large crypto liquidations and macro risk-off pressure",
        "event_type": "LIQUIDATION_CASCADE",
        "source": "Reuters via Investing.com",
        "source_type": "WIRE_OR_MAJOR_MEDIA",
        "news_time_utc": "2021-12-04T00:56:00Z",
        "source_url": "https://www.investing.com/news/forex-news/bitcoin-extends-downtrend-falls-12-1-to-47176-2699562",
    },
    "2021-06-21T06:00:00Z": {
        "event": "China tightened its bitcoin mining crackdown after Sichuan ordered mining projects to close",
        "event_type": "REGULATION",
        "source": "Guardian / Reuters",
        "source_type": "WIRE_OR_MAJOR_MEDIA",
        "news_time_utc": "2021-06-22T00:31:00Z",
        "source_url": "https://www.theguardian.com/technology/2021/jun/22/bitcoin-price-slumps-further-as-china-tightens-crackdown",
    },
    "2021-06-22T11:00:00Z": {
        "event": "China mining crackdown drove BTC lower before a sharp rebound",
        "event_type": "REGULATION",
        "source": "Guardian / Reuters",
        "source_type": "WIRE_OR_MAJOR_MEDIA",
        "news_time_utc": "2021-06-22T00:31:00Z",
        "source_url": "https://www.theguardian.com/technology/2021/jun/22/bitcoin-price-slumps-further-as-china-tightens-crackdown",
    },
    "2021-06-22T14:00:00Z": {
        "event": "China mining crackdown drove BTC lower before a sharp rebound",
        "event_type": "REGULATION",
        "source": "Guardian / Reuters",
        "source_type": "WIRE_OR_MAJOR_MEDIA",
        "news_time_utc": "2021-06-22T00:31:00Z",
        "source_url": "https://www.theguardian.com/technology/2021/jun/22/bitcoin-price-slumps-further-as-china-tightens-crackdown",
    },
    "2021-09-24T09:00:00Z": {
        "event": "PBOC declared all cryptocurrency-related transactions illegal",
        "event_type": "REGULATION",
        "source": "CNBC",
        "source_type": "NEWS_SITE",
        "news_time_utc": "2021-09-24T09:36:00Z",
        "source_url": "https://www.cnbc.com/2021/09/24/china-central-bank-vows-harsh-crackdown-on-cryptocurrency-industry.html",
    },
    "2021-10-15T01:00:00Z": {
        "event": "SEC was expected to allow the first U.S. bitcoin futures ETF to trade",
        "event_type": "ETF",
        "source": "CNBC",
        "source_type": "NEWS_SITE",
        "news_time_utc": "2021-10-15T14:57:00Z",
        "source_url": "https://www.cnbc.com/2021/10/15/the-sec-is-poised-to-allow-the-first-bitcoin-futures-etfs.html",
    },
    "2022-02-24T02:00:00Z": {
        "event": "Russia launched military strikes against Ukraine, driving a risk-off crypto selloff",
        "event_type": "WAR_GEOPOLITICS",
        "source": "Euronews / Reuters",
        "source_type": "WIRE_OR_MAJOR_MEDIA",
        "news_time_utc": "2022-02-24T11:06:00Z",
        "source_url": "https://www.euronews.com/next/2022/02/24/bitcoin-and-other-cryptocurrencies-plummet-after-russia-invades-ukraine",
    },
    "2022-02-24T19:00:00Z": {
        "event": "Russia-Ukraine invasion shock reversed into a BTC rebound after the initial risk-off move",
        "event_type": "WAR_GEOPOLITICS",
        "source": "Euronews / Reuters",
        "source_type": "WIRE_OR_MAJOR_MEDIA",
        "news_time_utc": "2022-02-24T11:06:00Z",
        "source_url": "https://www.euronews.com/next/2022/02/24/bitcoin-and-other-cryptocurrencies-plummet-after-russia-invades-ukraine",
    },
    "2022-05-11T11:00:00Z": {
        "event": "TerraUSD/LUNA collapse spilled into the broader crypto market",
        "event_type": "STABLECOIN",
        "source": "CNBC",
        "source_type": "NEWS_SITE",
        "news_time_utc": "2022-05-12T13:48:00Z",
        "source_url": "https://www.cnbc.com/2022/05/12/cryptocurrency-luna-now-almost-worthless-after-ust-falls-below-peg.html",
    },
    "2022-05-11T13:00:00Z": {
        "event": "TerraUSD/LUNA collapse spilled into the broader crypto market",
        "event_type": "STABLECOIN",
        "source": "CNBC",
        "source_type": "NEWS_SITE",
        "news_time_utc": "2022-05-12T13:48:00Z",
        "source_url": "https://www.cnbc.com/2022/05/12/cryptocurrency-luna-now-almost-worthless-after-ust-falls-below-peg.html",
    },
    "2022-05-12T04:00:00Z": {
        "event": "Terra validators halted the Terra blockchain amid UST/LUNA collapse",
        "event_type": "STABLECOIN",
        "source": "CoinDesk",
        "source_type": "CRYPTO_MEDIA",
        "news_time_utc": "2022-05-12T20:29:00Z",
        "source_url": "https://www.coindesk.com/business/2022/05/12/luna-issuer-terra-halts-blockchain-after-week-of-losses",
    },
    "2022-05-12T07:00:00Z": {
        "event": "Terra validators halted the Terra blockchain amid UST/LUNA collapse",
        "event_type": "STABLECOIN",
        "source": "CoinDesk",
        "source_type": "CRYPTO_MEDIA",
        "news_time_utc": "2022-05-12T20:29:00Z",
        "source_url": "https://www.coindesk.com/business/2022/05/12/luna-issuer-terra-halts-blockchain-after-week-of-losses",
    },
    "2022-06-15T17:00:00Z": {
        "event": "Federal Reserve raised rates by 75 bps, the largest hike in 28 years",
        "event_type": "MACRO",
        "source": "CoinDesk",
        "source_type": "CRYPTO_MEDIA",
        "news_time_utc": "2022-06-15T18:18:00Z",
        "source_url": "https://www.coindesk.com/markets/2022/06/15/fed-announces-biggest-interest-rate-hike-in-28-years-bitcoin-falls",
    },
    "2022-06-18T05:00:00Z": {
        "event": "Bitcoin broke below $20,000 amid Celsius stress, 3AC fears and broad risk-off selling",
        "event_type": "LIQUIDATION_CASCADE",
        "source": "Reuters via Euronews",
        "source_type": "WIRE_OR_MAJOR_MEDIA",
        "news_time_utc": "2022-06-18T08:50:00Z",
        "source_url": "https://www.euronews.com/next/2022/06/18/fintech-crypto-bitcoin",
    },
    "2022-06-18T21:00:00Z": {
        "event": "Bitcoin broke below $20,000 amid Celsius stress, 3AC fears and broad risk-off selling",
        "event_type": "LIQUIDATION_CASCADE",
        "source": "Reuters via Euronews",
        "source_type": "WIRE_OR_MAJOR_MEDIA",
        "news_time_utc": "2022-06-18T08:50:00Z",
        "source_url": "https://www.euronews.com/next/2022/06/18/fintech-crypto-bitcoin",
    },
    "2022-11-08T18:00:00Z": {
        "event": "Binance signed a non-binding LOI to acquire FTX after FTX liquidity crunch",
        "event_type": "EXCHANGE",
        "source": "CBS / AP",
        "source_type": "WIRE_OR_MAJOR_MEDIA",
        "news_time_utc": "2022-11-08T20:01:00Z",
        "source_url": "https://www.cbsnews.com/news/binance-buys-ftx-crypto-platform-exchange/",
    },
    "2022-11-09T20:00:00Z": {
        "event": "Binance backed out of the FTX acquisition after due diligence",
        "event_type": "EXCHANGE",
        "source": "TechCrunch",
        "source_type": "NEWS_SITE",
        "news_time_utc": "2022-11-09T21:06:00Z",
        "source_url": "https://techcrunch.com/2022/11/09/binance-backs-out-of-deal-to-buy-ftx/",
    },
    "2023-03-13T14:00:00Z": {
        "event": "Crypto rallied after U.S. authorities moved to protect SVB and Signature depositors",
        "event_type": "BANKING_CRISIS",
        "source": "Reuters via Investing.com",
        "source_type": "WIRE_OR_MAJOR_MEDIA",
        "news_time_utc": "2023-03-13T00:55:00Z",
        "source_url": "https://www.investing.com/news/forex-news/bitcoin-usdc-stablecoin-rally-after-us-intervenes-on-svb-3028401",
    },
    "2023-08-17T20:00:00Z": {
        "event": "BTC tumbled after reports that SpaceX wrote down and sold bitcoin holdings",
        "event_type": "CORPORATE_TREASURY",
        "source": "CNBC",
        "source_type": "NEWS_SITE",
        "news_time_utc": "2023-08-17T23:25:00Z",
        "source_url": "https://www.cnbc.com/2023/08/17/bitcoin-abruptly-tumbles-9percent-to-just-over-26000-late-thursday.html",
    },
    "2023-10-23T21:00:00Z": {
        "event": "BlackRock spot bitcoin ETF ticker appeared on DTCC list, boosting ETF approval expectations",
        "event_type": "ETF",
        "source": "The Block",
        "source_type": "CRYPTO_MEDIA",
        "news_time_utc": "2023-10-23T21:54:00Z",
        "source_url": "https://www.theblock.co/post/258041/blackrocks-spot-bitcoin-etf-appears-on-dtcc-website-with-ticker-ibtc",
    },
    "2024-01-03T11:00:00Z": {
        "event": "Matrixport report said SEC would reject spot bitcoin ETFs in January, sparking liquidation move",
        "event_type": "ETF",
        "source": "The Block",
        "source_type": "CRYPTO_MEDIA",
        "news_time_utc": "2024-01-03T12:20:00Z",
        "source_url": "https://www.theblock.co/post/270125/sec-will-reject-all-bitcoin-spot-etfs-in-january-says-matrixport-analyst",
    },
    "2024-01-09T20:00:00Z": {
        "event": "SEC X account was compromised and posted false spot bitcoin ETF approval",
        "event_type": "SOCIAL_POST",
        "source": "CoinDesk",
        "source_type": "CRYPTO_MEDIA",
        "news_time_utc": "2024-01-09T21:31:00Z",
        "source_url": "https://www.coindesk.com/policy/2024/01/09/sec-twitter-compromised-chair-gensler-says-after-account-said-bitcoin-etfs-approved",
    },
    "2024-01-11T15:00:00Z": {
        "event": "Spot bitcoin ETFs began trading after SEC approval",
        "event_type": "ETF",
        "source": "TechCrunch",
        "source_type": "NEWS_SITE",
        "news_time_utc": "2024-01-10T21:04:00Z",
        "source_url": "https://techcrunch.com/2024/01/10/sec-approves-spot-bitcoin-etf/",
    },
    "2024-03-05T18:00:00Z": {
        "event": "Bitcoin hit a new all-time high then quickly sold off, triggering heavy liquidations",
        "event_type": "LIQUIDATION_CASCADE",
        "source": "CNBC",
        "source_type": "NEWS_SITE",
        "news_time_utc": "2024-03-05T15:07:00Z",
        "source_url": "https://www.cnbc.com/2024/03/05/bitcoin-all-time-high.html",
    },
    "2024-04-13T19:00:00Z": {
        "event": "Iran attack on Israel triggered weekend risk-off move across crypto",
        "event_type": "WAR_GEOPOLITICS",
        "source": "MarketWatch",
        "source_type": "WIRE_OR_MAJOR_MEDIA",
        "news_time_utc": "2024-04-13T21:34:00Z",
        "source_url": "https://www.marketwatch.com/story/cryptocurrencies-plunge-as-iran-begins-attack-against-israel-b88450ed",
    },
    "2024-08-05T00:00:00Z": {
        "event": "Global risk-asset selloff and recession fears hit crypto, with BTC briefly below $50,000",
        "event_type": "MACRO",
        "source": "CNBC",
        "source_type": "NEWS_SITE",
        "news_time_utc": "2024-08-05T09:53:00Z",
        "source_url": "https://www.cnbc.com/2024/08/05/crypto-market-today.html",
    },
    "2024-08-05T05:00:00Z": {
        "event": "Global risk-asset selloff and recession fears hit crypto, with BTC briefly below $50,000",
        "event_type": "MACRO",
        "source": "CNBC",
        "source_type": "NEWS_SITE",
        "news_time_utc": "2024-08-05T09:53:00Z",
        "source_url": "https://www.cnbc.com/2024/08/05/crypto-market-today.html",
    },
    "2024-08-05T13:00:00Z": {
        "event": "Crypto rebounded intraday after global market selloff pushed BTC below $50,000",
        "event_type": "MACRO",
        "source": "CNBC",
        "source_type": "NEWS_SITE",
        "news_time_utc": "2024-08-05T09:53:00Z",
        "source_url": "https://www.cnbc.com/2024/08/05/crypto-market-today.html",
    },
    "2024-11-06T02:00:00Z": {
        "event": "Bitcoin jumped to a record as markets priced in a Trump election victory",
        "event_type": "POLITICS",
        "source": "Reuters via Investing.com",
        "source_type": "WIRE_OR_MAJOR_MEDIA",
        "news_time_utc": "2024-11-06T03:15:00Z",
        "source_url": "https://www.investing.com/news/forex-news/bitcoin-leaps-to-record-high-as-traders-lean-towards-trump-victory-3704070",
    },
    "2025-03-02T16:00:00Z": {
        "event": "Trump announced a U.S. strategic crypto reserve including bitcoin and ether",
        "event_type": "POLITICS",
        "source": "CNBC",
        "source_type": "NEWS_SITE",
        "news_time_utc": "2025-03-02T17:19:00Z",
        "source_url": "https://www.cnbc.com/2025/03/02/trump-announces-strategic-crypto-reserve-including-bitcoin-solana-xrp-and-more.html",
    },
    "2025-02-21T14:00:00Z": {
        "event": "Bybit suffered a roughly $1.5B ETH wallet hack, pressuring BTC and ETH",
        "event_type": "EXCHANGE_HACK",
        "source": "CoinDesk",
        "source_type": "CRYPTO_MEDIA",
        "news_time_utc": "2025-02-21T15:51:00Z",
        "source_url": "https://www.coindesk.com/markets/2025/02/21/bitcoin-ether-slumps-as-crypto-prices-crumble-on-report-of-massive-usd1-4b-bybit-security-incident",
    },
    "2025-04-09T16:00:00Z": {
        "event": "Trump announced a 90-day pause on some tariffs, sparking a broad risk-asset relief rally",
        "event_type": "POLITICS",
        "source": "CNBC",
        "source_type": "NEWS_SITE",
        "news_time_utc": "2025-04-09T18:22:00Z",
        "source_url": "https://www.cnbc.com/2025/04/09/bitcoin-surges-more-than-7percent-in-broad-market-relief-rally-as-trump-pauses-some-tariffs.html",
    },
    "2025-10-10T20:00:00Z": {
        "event": "Trump threatened massive China tariffs after rare earth export controls, triggering risk-off move",
        "event_type": "POLITICS",
        "source": "Politico",
        "source_type": "NEWS_SITE",
        "news_time_utc": "2025-10-10T15:42:30Z",
        "source_url": "https://www.politico.com/news/2025/10/10/trump-trade-war-china-00601968",
    },
}


def parse_utc(value: str) -> datetime:
    cleaned = value.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    parsed = datetime.fromisoformat(cleaned)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def iso_z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def dt_to_gdelt(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y%m%d%H%M%S")


def parse_gdelt_time(value: str) -> datetime | None:
    if not value:
        return None
    for fmt in ("%Y%m%dT%H%M%SZ", "%Y%m%d%H%M%S"):
        try:
            return datetime.strptime(value, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def normalized_text(value: str) -> str:
    return re.sub(r"\s+", " ", value.lower()).strip()


def contains_any(text: str, terms: list[str]) -> bool:
    lowered = normalized_text(text)
    return any(term in lowered for term in terms)


def pct_change(price: str, base: str) -> float | str:
    try:
        price_f = float(price)
        base_f = float(base)
        if base_f == 0:
            return ""
        return round((price_f / base_f - 1.0) * 100.0, 4)
    except (TypeError, ValueError):
        return ""


def domain_source_kind(domain: str) -> str:
    domain = normalized_text(domain)
    for kind, domains in SOURCE_KIND_DOMAINS.items():
        if any(domain == item or domain.endswith("." + item) for item in domains):
            return kind
    return "NEWS_SITE"


def classify_event(title: str) -> str:
    text = normalized_text(title)
    for event_type, keywords in TYPE_KEYWORDS.items():
        if any(keyword in text for keyword in keywords):
            return event_type
    return "MARKET_NEWS"


def build_queries(signal: str) -> list[str]:
    queries = [
        "bitcoin OR btc OR cryptocurrency OR crypto",
        '"bitcoin" "crypto market"',
    ]
    if signal == "SHORT":
        queries.extend(
            [
                '"bitcoin" crash OR "bitcoin" falls OR "crypto" selloff',
                '"bitcoin" liquidation OR "crypto" liquidation',
            ]
        )
    else:
        queries.extend(
            [
                '"bitcoin" rally OR "bitcoin" jumps OR "crypto" rally',
                '"bitcoin" surge OR "crypto" surge',
            ]
        )
    return queries


def fetch_gdelt(query: str, start: datetime, end: datetime, maxrecords: int, retries: int) -> list[dict[str, Any]]:
    params = {
        "query": query,
        "mode": "artlist",
        "format": "json",
        "startdatetime": dt_to_gdelt(start),
        "enddatetime": dt_to_gdelt(end),
        "maxrecords": str(maxrecords),
        "sort": "datedesc",
    }
    url = f"{GDELT_DOC_URL}?{urlencode(params)}"
    last_error: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            req = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
            with urlopen(req, timeout=45) as response:
                payload = response.read().decode("utf-8")
            data = json.loads(payload)
            articles = data.get("articles", [])
            return articles if isinstance(articles, list) else []
        except Exception as exc:
            last_error = exc
            if attempt < retries:
                time.sleep(1.5 * attempt)
    print(f"WARN: GDELT failed for {query!r}: {last_error}", flush=True)
    return []


def source_score(source_kind: str) -> int:
    return {
        "PRIMARY": 28,
        "WIRE_OR_MAJOR_MEDIA": 22,
        "CRYPTO_MEDIA": 18,
        "NEWS_SITE": 8,
    }.get(source_kind, 5)


def score_article(article: dict[str, Any], event: dict[str, str]) -> tuple[int, list[str]]:
    title = article.get("title", "") or ""
    domain = article.get("domain", "") or ""
    seen_dt = parse_gdelt_time(article.get("seendate", "") or "")
    if seen_dt is None:
        return 0, ["no timestamp"]

    entry_dt = parse_utc(event["entry_time_utc"])
    delta_minutes = abs((seen_dt - entry_dt).total_seconds()) / 60.0
    source_kind = domain_source_kind(domain)
    signal = event.get("binary_signal", "")

    score = source_score(source_kind)
    reasons: list[str] = [source_kind.lower()]

    if delta_minutes <= 120:
        score += 30
        reasons.append("within 2h")
    elif delta_minutes <= 360:
        score += 22
        reasons.append("within 6h")
    elif delta_minutes <= 720:
        score += 10
        reasons.append("within 12h")

    if contains_any(title, CRYPTO_TERMS):
        score += 20
        reasons.append("crypto title")

    if signal == "SHORT" and contains_any(title, SHORT_TERMS):
        score += 18
        reasons.append("short-direction wording")
    if signal == "BULLISH" and contains_any(title, BULLISH_TERMS):
        score += 18
        reasons.append("bullish-direction wording")

    event_type = classify_event(title)
    if event_type != "MARKET_NEWS":
        score += 10
        reasons.append(event_type.lower())

    if not title or not article.get("url"):
        score -= 25

    return score, reasons


def find_best_article(
    event: dict[str, str],
    before_hours: float,
    after_hours: float,
    maxrecords: int,
    retries: int,
    sleep_seconds: float,
) -> tuple[dict[str, Any] | None, int, list[str]]:
    entry_dt = parse_utc(event["entry_time_utc"])
    start = entry_dt - timedelta(hours=before_hours)
    end = entry_dt + timedelta(hours=after_hours)
    seen_urls: set[str] = set()
    best_article: dict[str, Any] | None = None
    best_score = 0
    best_reasons: list[str] = []

    for query in build_queries(event.get("binary_signal", "")):
        articles = fetch_gdelt(query, start, end, maxrecords, retries)
        if sleep_seconds:
            time.sleep(sleep_seconds)
        for article in articles:
            url = article.get("url", "")
            if not url or url in seen_urls:
                continue
            seen_urls.add(url)
            score, reasons = score_article(article, event)
            if score > best_score:
                best_article = article
                best_score = score
                best_reasons = reasons

    return best_article, best_score, best_reasons


def find_best_article_from_pool(event: dict[str, str], articles: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, int, list[str]]:
    best_article: dict[str, Any] | None = None
    best_score = 0
    best_reasons: list[str] = []
    for article in articles:
        score, reasons = score_article(article, event)
        if score > best_score:
            best_article = article
            best_score = score
            best_reasons = reasons
    return best_article, best_score, best_reasons


def fetch_daily_article_pool(
    events: list[dict[str, str]],
    before_hours: float,
    after_hours: float,
    maxrecords: int,
    retries: int,
    sleep_seconds: float,
) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, str]]] = {}
    for event in events:
        date_key = event.get("entry_time_utc", "")[:10]
        grouped.setdefault(date_key, []).append(event)

    pools: dict[str, list[dict[str, Any]]] = {}
    dates = sorted(grouped)
    for idx, date_key in enumerate(dates, start=1):
        day = datetime.fromisoformat(date_key).replace(tzinfo=timezone.utc)
        start = day - timedelta(hours=before_hours)
        end = day + timedelta(days=1, hours=after_hours)
        query = "bitcoin OR btc OR cryptocurrency OR crypto"
        if idx == 1 or idx == len(dates) or idx % 25 == 0:
            print(f"[news {idx}/{len(dates)}] {date_key}", flush=True)
        articles = fetch_gdelt(query, start, end, maxrecords, retries)
        pools[date_key] = articles
        if sleep_seconds:
            time.sleep(sleep_seconds)
    return pools


def linked_row(event: dict[str, str], article: dict[str, Any], score: int, reasons: list[str]) -> dict[str, Any]:
    news_dt = parse_gdelt_time(article.get("seendate", "") or "")
    entry_dt = parse_utc(event["entry_time_utc"])
    delta = ""
    if news_dt is not None:
        delta = round((news_dt - entry_dt).total_seconds() / 60.0, 1)

    title = article.get("title", "") or ""
    domain = article.get("domain", "") or ""
    row = {
        "rank": event.get("volatility_rank_id", ""),
        "entry_time_utc": event.get("entry_time_utc", ""),
        "signal": event.get("binary_signal", ""),
        "move_pct": event.get("max_abs_move_pct", ""),
        "entry_price": event.get("entry_price", ""),
        "window_low": event.get("window_low", ""),
        "window_high": event.get("window_high", ""),
        "price_4h": event.get("price_4h", ""),
        "price_12h": event.get("price_12h", ""),
        "change_4h_pct": pct_change(event.get("price_4h", ""), event.get("entry_price", "")),
        "change_12h_pct": pct_change(event.get("price_12h", ""), event.get("entry_price", "")),
        "event": title or "UNKNOWN",
        "event_type": classify_event(title),
        "source": domain or "UNKNOWN",
        "source_type": domain_source_kind(domain) if domain else "UNKNOWN",
        "news_time_utc": iso_z(news_dt) if news_dt else "",
        "source_url": article.get("url", ""),
    }
    row.update(candle_output_values(event))
    return row


def base_output_row(event: dict[str, str]) -> dict[str, Any]:
    row = {
        "rank": event.get("volatility_rank_id", ""),
        "entry_time_utc": event.get("entry_time_utc", ""),
        "signal": event.get("binary_signal", ""),
        "move_pct": event.get("max_abs_move_pct", ""),
        "entry_price": event.get("entry_price", ""),
        "window_low": event.get("window_low", ""),
        "window_high": event.get("window_high", ""),
        "price_4h": event.get("price_4h", ""),
        "price_12h": event.get("price_12h", ""),
        "change_4h_pct": pct_change(event.get("price_4h", ""), event.get("entry_price", "")),
        "change_12h_pct": pct_change(event.get("price_12h", ""), event.get("entry_price", "")),
        "event": "UNKNOWN",
        "event_type": "UNKNOWN",
        "source": "UNKNOWN",
        "source_type": "UNKNOWN",
        "news_time_utc": "",
        "source_url": "",
    }
    row.update(candle_output_values(event))
    return row


def candle_output_values(event: dict[str, str]) -> dict[str, Any]:
    return {column: event.get(column, "") for column in CANDLE_COLUMNS}


def manual_linked_row(event: dict[str, str]) -> dict[str, Any] | None:
    entry_time = event.get("entry_time_utc", "")
    link = MANUAL_LINKS.get(entry_time)
    if not link and entry_time:
        entry_dt = parse_utc(entry_time)
        best_key = ""
        best_delta = 6 * 60 * 60 + 1
        for key in MANUAL_LINKS:
            if key[:10] != entry_time[:10]:
                continue
            delta = abs((parse_utc(key) - entry_dt).total_seconds())
            if delta < best_delta:
                best_delta = delta
                best_key = key
        if best_key and best_delta <= 6 * 60 * 60:
            link = MANUAL_LINKS[best_key]
    if not link:
        return None
    row = base_output_row(event)
    row.update(link)
    return row


def read_events(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def write_excel(path: Path, rows: list[dict[str, Any]]) -> None:
    with pd.ExcelWriter(path, engine="xlsxwriter") as writer:
        df = pd.DataFrame(rows, columns=OUTPUT_COLUMNS)
        df.to_excel(writer, sheet_name="events", index=False)
        worksheet = writer.sheets["events"]
        worksheet.freeze_panes(1, 0)
        if not df.empty:
            worksheet.autofilter(0, 0, len(df), len(df.columns) - 1)
        for idx, column in enumerate(df.columns):
            width = max(12, min(55, len(str(column)) + 4))
            worksheet.set_column(idx, idx, width)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Link BTC volatility events to nearby news sources.")
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, default=Path("."))
    parser.add_argument("--output", type=Path, default=Path("btc_binance_1h_volatility_events_linked.xlsx"))
    parser.add_argument("--limit-events", type=int, default=0)
    parser.add_argument("--min-rank", type=int, default=1)
    parser.add_argument("--max-rank", type=int, default=0)
    parser.add_argument("--before-hours", type=float, default=6.0)
    parser.add_argument("--after-hours", type=float, default=6.0)
    parser.add_argument("--maxrecords", type=int, default=75)
    parser.add_argument("--min-score", type=int, default=68)
    parser.add_argument("--sleep", type=float, default=0.2)
    parser.add_argument("--retries", type=int, default=2)
    parser.add_argument("--no-web", action="store_true", help="Use only built-in manual links, everything else UNKNOWN.")
    parser.add_argument("--per-event-web", action="store_true", help="Slower but deeper per-event search.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)

    events = read_events(args.input)
    events = [row for row in events if int(row.get("volatility_rank_id", "0") or 0) >= args.min_rank]
    if args.max_rank:
        events = [row for row in events if int(row.get("volatility_rank_id", "0") or 0) <= args.max_rank]
    events = sorted(events, key=lambda row: int(row.get("volatility_rank_id", "0") or 0))
    if args.limit_events:
        events = events[: args.limit_events]

    article_pools: dict[str, list[dict[str, Any]]] = {}
    if not args.no_web and not args.per_event_web:
        article_pools = fetch_daily_article_pool(
            events=events,
            before_hours=args.before_hours,
            after_hours=args.after_hours,
            maxrecords=args.maxrecords,
            retries=args.retries,
            sleep_seconds=args.sleep,
        )

    output_rows: list[dict[str, Any]] = []
    linked_count = 0
    manual_count = 0

    for idx, event in enumerate(events, start=1):
        rank = event.get("volatility_rank_id", "")
        if idx == 1 or idx == len(events) or idx % 50 == 0:
            print(f"[match {idx}/{len(events)}] rank={rank}", flush=True)
        manual_row = manual_linked_row(event)
        if manual_row:
            output_rows.append(manual_row)
            linked_count += 1
            manual_count += 1
            continue

        if args.no_web:
            output_rows.append(base_output_row(event))
            continue

        if args.per_event_web:
            article, score, reasons = find_best_article(
                event=event,
                before_hours=args.before_hours,
                after_hours=args.after_hours,
                maxrecords=args.maxrecords,
                retries=args.retries,
                sleep_seconds=args.sleep,
            )
        else:
            date_key = event.get("entry_time_utc", "")[:10]
            article, score, reasons = find_best_article_from_pool(event, article_pools.get(date_key, []))
        if article is None or score < args.min_score:
            output_rows.append(base_output_row(event))
        else:
            output_rows.append(linked_row(event, article, score, reasons))
            linked_count += 1

    output_xlsx = args.output if args.output.is_absolute() else args.output_dir / args.output
    write_excel(output_xlsx, output_rows)

    summary = {
        "input": str(args.input),
        "events_checked": len(events),
        "rows_written": len(output_rows),
        "linked_events": linked_count,
        "manual_seed_links": manual_count,
        "unknown_events": len(output_rows) - linked_count,
        "output_xlsx": str(output_xlsx),
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
