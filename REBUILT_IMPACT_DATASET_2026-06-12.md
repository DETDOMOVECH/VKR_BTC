# Rebuilt BTC Impact Dataset

Date: 2026-06-12

Primary output:

`runtime_outputs/btc_events_rebuilt_impact_h8_abs4_2026-06-12.xlsx`

Dataset name:

`btc_events_rebuilt_impact_h8_abs4`

## Basis

The rebuild uses the existing hourly BTC event path file:

`runtime_outputs/btc_events_variant_2_recommended_multihorizon_enriched_sources.xlsx`

It does not overwrite the previous submitted project version.

## Impact Horizon Calibration

Calibration sample:

- top 20 unique linked news events;
- ranked by original `move_pct`;
- duplicate news links collapsed by `source_url + news_time_utc`.

Measured effect path:

- absolute price change from event entry over 1h to 12h;
- hour of absolute peak;
- hour where 80% of absolute peak is reached;
- plateau hour where the remaining improvement to peak is <= 1 percentage point.

Calibration result:

- mean plateau hour: 8.1h;
- median plateau hour: 7.5h;
- mean hour reaching 80% of absolute peak: 7.4h;
- selected working horizon: 8 hourly candles.

## Event Selection Rule

An event enters the rebuilt dataset if:

- max absolute BTC move within the 8h horizon is >= 4%;
- duplicate `event_time_utc` rows are collapsed;
- when duplicates exist, the row with better source quality is preferred.

The resulting direction is derived from the actual 8h impact peak:

- `BULLISH` if the largest absolute move is upward;
- `SHORT` if the largest absolute move is downward.

## Dataset Size

- input rows: 947;
- rebuilt events: 224;
- threshold: absolute move >= 4%;
- horizon: 8 hourly candles.

Source quality:

- `linked_source`: 18;
- `post_factum_source`: 30;
- `generic_source_url`: 10;
- `needs_source_research`: 166.

Event-type coverage:

- `UNKNOWN`: 166;
- `REGULATION`: 18;
- `MACRO`: 11;
- `ETF`: 8;
- `SOCIAL_POST`: 5;
- `LIQUIDATION_CASCADE`: 4;
- `STABLECOIN`: 3;
- `EXCHANGE`: 3;
- `POLITICS`: 2;
- `RUMOR`: 1;
- `MACRO_MARKET_STRESS`: 1;
- `BANKING_CRISIS`: 1;
- `WAR_GEOPOLITICS`: 1.

Impact direction:

- `SHORT`: 117;
- `BULLISH`: 107.

## Interpretation

This is now the working price-impact dataset. It is broader than the prior
154-event linked-news sample because it keeps all >=4% 8h BTC impact events,
even when a news source is not yet found.

The dataset should be treated in two layers:

1. Price-impact candidates: all 224 rows.
2. Validated news-linked events: rows with usable source quality.

The `unknown_source_todo` sheet is the next research queue for finding event
causes and source URLs.

## Trump / Truth Social Layer

Truth Social collection output:

`runtime_outputs/truthsocial_realDonaldTrump_posts_rebuilt_2026-06-12.xlsx`

Curated market candidates:

`runtime_outputs/truthsocial_trump_curated_market_candidates_2026-06-12.xlsx`

Deep headed collection output:

`runtime_outputs/truthsocial_realDonaldTrump_posts_deep_headed_2026-06-12.xlsx`

Deep curated market candidates:

`runtime_outputs/truthsocial_trump_curated_market_candidates_deep_2026-06-12.xlsx`

Convenience workbook with the deep Trump candidates included in the common
event table:

`runtime_outputs/btc_events_rebuilt_impact_h8_abs4_with_trump_truthsocial_deep_2026-06-12.xlsx`

Feature-complete workbook with BTC 1h candle features filled for Trump rows:

`runtime_outputs/btc_events_rebuilt_impact_h8_abs4_with_trump_truthsocial_features_2026-06-12.xlsx`

Trump BTC 1h candle cache:

`runtime_outputs/btc_trump_truthsocial_1h_candles_2026-06-12.json`

Important sheets in that workbook:

- `all_events_with_trump`: 224 rebuilt BTC impact events + 14 curated Trump
  market candidates;
- `all_events_with_all_trump_posts`: 224 rebuilt BTC impact events + 114 clean
  Trump posts for manual review;
- `trump_rows_added`: only the 14 curated Trump market candidates;
- `trump_all_post_rows`: all 114 clean Trump posts with
  `truthsocial_market_candidate` set to `true` for the 14 curated candidates;
- `truthsocial_clean_posts`: clean source posts before conversion into event
  rows.

Initial collection result:

- total rows collected: 183;
- clean `@realDonaldTrump` text posts with real account URLs: 28;
- non-empty collected text rows before account-url cleanup: 29;
- curated market candidates: 7.

Deep headed collection result:

- total rows collected: 297;
- clean `@realDonaldTrump` text posts with real account URLs: 114;
- clean post date range: `2026-06-03T00:39:20Z` to
  `2026-06-12T13:59:27Z`;
- curated market candidates: 14.
- common strict event sheet rows: 238;
- common wide review sheet rows: 338.

Trump candle feature result:

- candle source: Binance public `BTCUSDT` 1h klines;
- feature generation time: `2026-06-12T16:10:06Z`;
- candles fetched: 233;
- closed candles used: 232;
- strict Trump candidate rows with full 8h closed windows: 13;
- strict Trump candidate rows with partial closed windows: 1;
- wide all-Trump-post rows with full 8h closed windows: 112;
- wide all-Trump-post rows with partial closed windows: 2.

The latest curated Trump row at `2026-06-12T13:40:42Z` has only a partial
2-hour closed window at generation time. Its `change_8h_pct` remains empty until
enough future candles close. The other 13 curated Trump rows have the same core
impact fields filled as the rebuilt BTC events: `entry_price`, `move_pct`,
`change_1h_pct` to `change_8h_pct`, `max_abs_change_horizon_pct`,
`impact_peak_hour`, `impact_peak_change_pct`, `impact_direction_by_horizon`, and
`signal`.

At generation time, none of the 14 curated Trump rows reached the rebuilt
dataset threshold of `abs(max impact) >= 4%` within the available 1h candle
window. They remain useful for Trump/social-source analysis, but not as
threshold-qualified BTC impact events yet.

Deep curated candidate types:

- `WAR_GEOPOLITICS_OIL`: 9;
- `MACRO_TRADE_DATA_LOW_PRIORITY`: 2;
- `MACRO_JOBS_INFLATION_STOCKS`: 1;
- `MACRO_JOBS_LOW_PRIORITY`: 1;
- `REGULATORY_PERSONNEL_LOW_PRIORITY`: 1.

Important limitation:

The original rebuilt local BTC event dataset ended before the newly collected
Truth Social posts. The feature-complete workbook fixes this for the June 2026
Trump layer by fetching fresh BTC 1h candles and marking each row as either a
full or partial price window. Rows still should not be treated as historical
`>=4%` impact events unless their calculated `max_abs_change_horizon_pct`
passes the threshold.

Why the curated Trump set is small:

- the first visible/current Truth Social collection with `--scrolls 8` yielded
  only 28 clean real account text posts;
- a deeper visible run with `--scrolls 80` improved this to 114 clean posts, but
  the accessible scroll window still covered only `2026-06-03` to `2026-06-12`;
- older 2023-2025 rows in the raw workbook are mostly API/DOM noise such as
  group links without usable Trump post text;
- the market filter was deliberately strict and kept only posts with direct
  market relevance, mostly Iran/oil/Hormuz geopolitical risk.

## Next Work

1. Use `unknown_source_todo` to research the 166 source-missing events.
2. Add exact source URLs and event types for the largest unknown moves first.
3. Fetch fresh BTC candles beyond `2026-03-02` before validating the June 2026
   Truth Social candidates.
4. Rerun strategy tests on the rebuilt dataset using source-quality filters:
   `linked_source` only, then `linked_source + generic_source_url`, then all
   researched sources.
