# Simulation Audit: 154 Linked BTC News Events

Date: 2026-06-12

Audited files:

- `runtime_outputs/btc_news_event_risk_management_experiment_1m.xlsx`
- `runtime_outputs/btc_news_event_risk_management_experiment_15m.xlsx`
- `runtime_outputs/btc_news_event_timeframe_comparison_15m_vs_1m.xlsx`
- `runtime_outputs/btc_events_variant_2_recommended_multihorizon_enriched_sources.xlsx`

## Short Answer

The 1m simulation was already performed on the available 154 linked events. It
materially improves practical strategy results versus the old baseline, but the
dataset is not clean enough to treat the result as final live-system proof.

Use 1m candles for execution-level strategy simulation. Keep 15m as a baseline
and screening layer.

## Core Sample

- Total event rows in enriched file: 947
- Linked rows with `source_url`: 154
- Rows skipped because of missing `source_url`: 793
- Unique `source_url + news_time_utc` pairs inside linked rows: 130
- Direction labels are oracle/proxy labels from the event dataset, not an
  independent live LLM classifier.

## 1m Portfolio Results

Practical strategies, excluding the unrealistic `control_hold_12h_no_stop`:

| Strategy | Trades | Positive Rate | Nonnegative Rate | Avg PnL | Sum PnL | Profit Factor | Total Return | Max DD |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `trailing3p0_sl1p5_be1p0` | 127 | 43.31% | 76.38% | 1.06% | 134.62% | 4.07 | 265.85% | -5.86% |
| `fixed_sl3p0_tr1p5_be1p0` | 125 | 64.80% | 88.80% | 1.03% | 128.28% | 5.28 | 249.86% | -5.94% |
| `entry_delay_60m_sl1p5_tr1p5_be1p0` | 130 | 64.62% | 77.69% | 0.99% | 129.33% | 4.12 | 253.11% | -5.91% |
| `entry_delay_30m_sl1p5_tr1p5_be1p0` | 125 | 62.40% | 78.40% | 0.97% | 121.76% | 4.08 | 228.00% | -7.28% |
| `baseline_sl0p7_tr1p5_be1p0` | 130 | 36.92% | 50.77% | 0.38% | 48.92% | 2.09 | 60.35% | -9.31% |

## Main Strategy Finding

The low win rate problem was largely a strategy/risk-management problem, not
only a signal problem.

The old baseline used a 0.7% stop. In the 1m recovery analysis, 82 baseline
stop-loss trades later moved favorably after the stop:

- 72 of 82 later reached +0.5%
- 67 of 82 later reached +1.0%
- 60 of 82 later reached +1.5%

This supports the hypothesis that the stop was too tight for post-news BTC
volatility. Entry delay and wider fixed stops reduce early stop-outs and improve
P/L.

## 15m vs 1m

| Strategy | 15m Return | 1m Return | 15m PF | 1m PF | 15m Max DD | 1m Max DD |
|---|---:|---:|---:|---:|---:|---:|
| `trailing3p0_sl1p5_be1p0` | 120.22% | 265.85% | 2.70 | 4.07 | -7.28% | -5.86% |
| `fixed_sl3p0_tr1p5_be1p0` | 106.71% | 249.86% | 2.47 | 5.28 | -8.73% | -5.94% |
| `entry_delay_30m_sl1p5_tr1p5_be1p0` | 152.97% | 228.00% | 2.91 | 4.08 | -8.67% | -7.28% |
| `baseline_sl0p7_tr1p5_be1p0` | 48.90% | 60.35% | 1.91 | 2.09 | -6.02% | -9.31% |

1m is preferable because stop-loss, trailing-stop, and breakeven mechanics
depend on intrabar order. 15m OHLC cannot reliably reveal whether a stop or
take-profit happened first inside the same candle.

## Data Quality Problems

### 1. Oracle/Proxy Signal Leakage

The trade direction comes from the historical event row signal. That signal is
price-derived, not independently generated from the news text before the move.

This means the experiment validates risk-management mechanics under an assumed
correct direction. It does not yet validate a live news-classification system.

### 2. Post-Factum News Timing

Among the 154 linked rows:

- 73 rows have `news_time_utc <= event_time_utc`
- 81 rows have `news_time_utc > event_time_utc`
- only 54 rows have absolute delay within 60 minutes
- 111 rows have absolute delay within 3 hours

Performance is much stronger when the article appears after the price event.
That is a warning sign: those articles may be explaining a completed move
instead of causing it.

For `entry_delay_30m_sl1p5_tr1p5_be1p0`:

- News before/same event: avg PnL 0.42%, PF 1.80
- News after event: avg PnL 1.44%, PF 11.31

For `fixed_sl3p0_tr1p5_be1p0`:

- News before/same event: avg PnL 0.67%, PF 2.62
- News after event: avg PnL 1.33%, PF 15.89

This does not invalidate the whole sample, but it means the highest headline
returns likely contain post-factum linkage bias.

### 3. Duplicate News Links

154 linked rows collapse to 130 unique `source_url + news_time_utc` pairs.

Examples:

- Guardian China crackdown article: 10 linked event rows
- CNBC Elon Musk Twitter bio article: 4 linked event rows
- China State Council crypto crackdown item: 3 linked event rows
- Celsius blog item: 3 linked event rows

The single-position portfolio reduces overlap, but duplicated causal evidence
still inflates the apparent sample size.

### 4. Weak Source URLs

Several official macro rows use generic homepages rather than exact release
URLs:

- `https://www.bls.gov/`: 23 rows
- `https://www.federalreserve.gov/`: 7 rows
- `http://www.bea.gov` / `http://www.bea.gov/`: 6 rows

These rows may be valid macro timestamps, but the source evidence is weaker
than article-level or release-level URLs.

## Cost Sensitivity

Approximate round-trip cost stress test on 1m portfolio results:

| Strategy | Gross Avg PnL | Net Avg at 0.2% Cost | Net Avg at 0.5% Cost | Net Avg at 1.0% Cost |
|---|---:|---:|---:|---:|
| `trailing3p0_sl1p5_be1p0` | 1.06% | 0.86% | 0.56% | 0.06% |
| `fixed_sl3p0_tr1p5_be1p0` | 1.03% | 0.83% | 0.53% | 0.03% |
| `entry_delay_30m_sl1p5_tr1p5_be1p0` | 0.97% | 0.77% | 0.47% | -0.03% |
| `baseline_sl0p7_tr1p5_be1p0` | 0.38% | 0.18% | -0.12% | -0.62% |

The better 1m strategies have a meaningful gross edge buffer. The old baseline
does not.

## Code/Methodology Fix

In the new working copy, `btc_news_event_risk_experiment.py` was patched so the
methodology sheet records the actual interval and default output/cache names are
interval-aware:

- 15m output: `btc_news_event_risk_management_experiment_15m.xlsx`
- 1m output: `btc_news_event_risk_management_experiment_1m.xlsx`
- 15m cache: `btc_news_event_12h_candle_cache.json`
- 1m cache: `btc_news_event_12h_candle_cache_1m.json`

## Practical Conclusion

The 1m results are strong enough to stop relying on 15m as the final execution
test. However, the next validation step should not be another blind strategy
optimization. It should clean the event/news sample:

1. deduplicate by `source_url + news_time_utc`;
2. flag or exclude post-factum links where news appears after the price event;
3. replace generic official homepages with exact release URLs where possible;
4. rerun the top strategies on strict subsets;
5. then evaluate an independent LLM/news-direction signal instead of the
   oracle/proxy direction.

Until this is done, the strongest defensible claim is:

> On the only currently validated linked-event sample, 1m execution simulation
> shows that the old low-winrate problem was mainly caused by too-tight/too-early
> stops, while the absolute profitability level is still biased upward by
> oracle direction labels and imperfect news-event linkage.
