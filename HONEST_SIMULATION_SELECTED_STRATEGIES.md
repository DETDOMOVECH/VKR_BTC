# Honest 1m Simulation: Selected Strategies

Date: 2026-06-12

Outputs:

- `runtime_outputs/btc_news_event_risk_management_honest_selected_1m.xlsx`
- `runtime_outputs/btc_news_event_risk_management_honest_selected_15m.xlsx`
- `runtime_outputs/btc_news_event_honest_selected_summary_1m_vs_15m.xlsx`

## Filter

The strict sample uses only events that pass all conditions:

- non-generic `source_url`;
- `news_time_utc <= event_time_utc`;
- news is not more than 180 minutes before the event;
- duplicate news links are deduplicated by `source_url + news_time_utc`.

Result:

- full enriched rows: 947;
- linked rows before strict filter: 154;
- honest linked rows used in simulation: 43.

Filtered out from linked rows:

- post-factum news: 60;
- generic source URL: 36;
- news too early: 15.

The 793 rows without `source_url` remain skipped.

## Strategies

Simulated strategies:

- `baseline_sl0p7_tr1p5_be1p0`;
- `trailing3p0_sl1p5_be1p0`;
- `fixed_sl3p0_tr1p5_be1p0`;
- `entry_delay_30m_sl1p5_tr1p5_be1p0`;
- `entry_delay_60m_sl1p5_tr1p5_be1p0`;
- `control_hold_12h_no_stop` as a benchmark, not an executable risk-managed strategy.

## 1m Main Results

| Strategy | Trades | Positive Rate | Nonnegative Rate | Avg PnL | Profit Factor | Total Return | Max DD |
|---|---:|---:|---:|---:|---:|---:|---:|
| `control_hold_12h_no_stop` | 41 | 63.41% | 63.41% | 1.49% | 4.28 | 80.21% | -9.26% |
| `entry_delay_60m_sl1p5_tr1p5_be1p0` | 43 | 48.84% | 65.12% | 0.42% | 1.85 | 18.78% | -5.64% |
| `fixed_sl3p0_tr1p5_be1p0` | 41 | 46.34% | 75.61% | 0.35% | 1.74 | 14.59% | -6.03% |
| `trailing3p0_sl1p5_be1p0` | 41 | 21.95% | 56.10% | 0.29% | 1.46 | 11.09% | -8.21% |
| `entry_delay_30m_sl1p5_tr1p5_be1p0` | 41 | 41.46% | 53.66% | -0.00% | 0.99 | -0.82% | -8.21% |
| `baseline_sl0p7_tr1p5_be1p0` | 42 | 11.90% | 21.43% | -0.34% | 0.38 | -13.59% | -16.09% |

## 15m Validation Results

| Strategy | Trades | Positive Rate | Avg PnL | Profit Factor | Total Return | Max DD |
|---|---:|---:|---:|---:|---:|---:|
| `control_hold_12h_no_stop` | 41 | 63.41% | 1.44% | 4.26 | 76.91% | -9.26% |
| `entry_delay_60m_sl1p5_tr1p5_be1p0` | 43 | 41.86% | 0.08% | 1.17 | 3.15% | -7.73% |
| `fixed_sl3p0_tr1p5_be1p0` | 42 | 42.86% | -0.03% | 0.96 | -1.73% | -9.75% |
| `trailing3p0_sl1p5_be1p0` | 42 | 16.67% | -0.08% | 0.88 | -4.49% | -19.41% |
| `entry_delay_30m_sl1p5_tr1p5_be1p0` | 42 | 33.33% | -0.21% | 0.69 | -8.76% | -11.83% |
| `baseline_sl0p7_tr1p5_be1p0` | 42 | 14.29% | -0.39% | 0.30 | -15.09% | -16.68% |

## Cost Sensitivity

1m results after subtracting a simple round-trip cost from each trade:

| Strategy | Gross Avg PnL | Avg at 0.2% Cost | PF at 0.2% Cost | Avg at 0.5% Cost | PF at 0.5% Cost |
|---|---:|---:|---:|---:|---:|
| `entry_delay_60m_sl1p5_tr1p5_be1p0` | 0.42% | 0.22% | 1.37 | -0.08% | 0.90 |
| `fixed_sl3p0_tr1p5_be1p0` | 0.35% | 0.15% | 1.26 | -0.15% | 0.81 |
| `trailing3p0_sl1p5_be1p0` | 0.29% | 0.09% | 1.12 | -0.21% | 0.80 |
| `entry_delay_30m_sl1p5_tr1p5_be1p0` | -0.00% | -0.20% | 0.75 | -0.50% | 0.50 |
| `baseline_sl0p7_tr1p5_be1p0` | -0.34% | -0.54% | 0.26 | -0.84% | 0.16 |

## Interpretation

The honest filter sharply reduces the apparent edge. This is expected and
healthy: the previous 154-event run contained post-factum links, repeated news
links, and generic official URLs.

Main findings:

- The old baseline is not usable on the strict sample. Its 0.7% stop is too
  tight and produces a very low positive rate.
- `entry_delay_60m_sl1p5_tr1p5_be1p0` is the best practical candidate because
  it is positive on both 1m and 15m validation.
- `fixed_sl3p0_tr1p5_be1p0` is positive on 1m but does not validate on 15m.
  Keep it as a secondary candidate, not the primary conclusion.
- `trailing3p0_sl1p5_be1p0` is too low-winrate on the strict sample and is
  fragile after costs.
- `entry_delay_30m_sl1p5_tr1p5_be1p0` does not survive strict filtering.
- The control hold benchmark remains strong, which suggests event direction has
  value, but it is not a directly executable risk-managed strategy.

## Current Defensible Conclusion

For the next iteration, use 1m candles as the primary execution simulation and
15m as validation. On the strict 43-event sample, only the 60-minute delayed
entry strategy remains clearly worth carrying forward as the primary practical
strategy. The 3% fixed-stop strategy is worth retesting, but the edge is not yet
robust enough to claim readiness for live trading.
