# Linked Source Trading Simulation - 2026-06-12

Output workbook:

`runtime_outputs/linked_source_events_trading_simulation_1m_15m_2026-06-12.xlsx`

Input workbook:

`runtime_outputs/btc_events_rebuilt_impact_h8_abs4_with_trump_truthsocial_features_2026-06-12.xlsx`

Input sheet:

`all_events_with_trump`

## Event Filter

Rows are included when:

- `source_url` is non-empty;
- `signal` is `BULLISH` or `SHORT`;
- a complete 12-hour BTCUSDT candle window exists after `news_time_utc`.

Entry time is `news_time_utc` rounded up to the next candle open for each
timeframe. If `news_time_utc` is missing, `event_time_utc` is used.

## Sample Size

- events with source URLs before candle filtering: 72;
- events used on 1m candles: 71;
- events used on 15m candles: 71;
- skipped: 1 latest Trump row at `2026-06-12T13:40:42Z`, because its 12-hour
  future candle window had not closed yet.

Used source-quality mix:

- `post_factum_source`: 30;
- `linked_source`: 18;
- `truthsocial_primary_source_full_price_window`: 13;
- `generic_source_url`: 10.

Chronological coverage for the full independent sample:

- start: `2021-01-08T13:30:00Z`;
- end: `2026-06-11T18:00:34Z`.

## Workbook Sheets

- `summary_by_strategy`: summary by timeframe, strategy, and sample type;
- `ranking_1m`: single-position portfolio ranking for 1m;
- `trades_1m`: all independent 1m trades;
- `portfolio_trades_1m`: non-overlapping selected 1m trades;
- `ranking_15m`: single-position portfolio ranking for 15m;
- `trades_15m`: all independent 15m trades;
- `portfolio_trades_15m`: non-overlapping selected 15m trades;
- `events_with_source_url`: source-linked events and usage flags;
- `skipped_events`: skipped rows and reasons;
- `candle_diagnostics`: cache/request diagnostics;
- `methodology`: rules and caveats.

## Top Practical Portfolio Results

Control and diagnostic variants are useful as benchmarks, but practical
strategies should be read separately.

1m practical top:

- `fixed_sl3p0_tr1p5_be1p0`: 51 portfolio events, winrate 68.63%, PL sum
  74.26%, portfolio return 107.01%, profit factor 17.66;
- `trailing2p5_sl1p5_be1p0`: 50 events, winrate 48.00%, PL sum 73.33%,
  portfolio return 103.33%, profit factor 6.43;
- `trailing3p0_sl1p5_be1p0`: 50 events, winrate 46.00%, PL sum 72.94%,
  portfolio return 102.40%, profit factor 6.40.

15m practical top:

- `entry_delay_30m_sl1p5_tr1p5_be1p0`: 60 portfolio events, winrate 55.00%,
  PL sum 59.06%, portfolio return 78.02%, profit factor 4.58;
- `entry_delay_15m_sl1p5_tr1p5_be1p0`: 65 events, winrate 55.38%, PL sum
  50.18%, portfolio return 62.71%, profit factor 3.23;
- `breakeven_none_sl1p5_tr1p5`: 63 events, winrate 73.02%, PL sum 49.92%,
  portfolio return 62.55%, profit factor 2.99.

## Caveat

The signal is still the dataset/oracle direction, not an independent live LLM
classification. Results are useful for comparing timeframe and risk-management
mechanics, but should not be treated as a fully live trading validation yet.
