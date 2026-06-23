# Top-3 Strategy + Hold-8h Hourly Diagnostics - 2026-06-12

Output workbook:

`runtime_outputs/top3_strategies_plus_hold8h_1m_hourly_diagnostics_2026-06-12.xlsx`

Source simulation workbook:

`runtime_outputs/linked_source_events_trading_simulation_1m_15m_2026-06-12.xlsx`

Event input workbook:

`runtime_outputs/btc_events_rebuilt_impact_h8_abs4_with_trump_truthsocial_features_2026-06-12.xlsx`

## Selection Rule

The top 3 strategies were selected from the prior simulation workbook using:

- timeframe: `1m`;
- sample type: `independent_all_trades`;
- ranking metric: `pl_sum_pct`;
- excluded groups: `control` and `diagnostic`.

Selected strategies:

1. `fixed_sl3p0_tr1p5_be1p0`;
2. `entry_delay_15m_sl1p5_tr1p5_be1p0`;
3. `fixed_sl2p5_tr1p5_be1p0`;
4. manual diagnostic: `hold_8h_no_stop`.

## Workbook Structure

- `strategy_summary`: compact comparison across the 4 strategies;
- `top3_selection`: exact rows used to choose the top 3;
- `01_sl3p0_tr1p5_be1p0`: 71 event rows with hourly 1m aggregation;
- `02_delay_15m`: 71 event rows with hourly 1m aggregation;
- `03_sl2p5_tr1p5_be1p0`: 71 event rows with hourly 1m aggregation;
- `04_hold_8h_no_stop`: 71 event rows with hourly 1m aggregation;
- `skipped_events`: incomplete-window events;
- `candle_diagnostics`: cache diagnostics;
- `methodology`: assumptions and caveats.

Each strategy sheet has one row per event. The columns `h01_*` to `h08_*`
aggregate minute candles into hourly OHLC/path fields after the strategy entry.

## Key Diagnostic Results

Across the 71 used linked-source events:

- average dataset max absolute move: 5.96%;
- average 1m-derived absolute max over first 8h: 6.31%;
- average direction-aware MFE over first 8h: 5.41%;
- average PL if simply holding 8h: 2.20%.

Strategy comparison:

- `fixed_sl3p0_tr1p5_be1p0`: avg PL 1.11%, sum PL 78.54%, captures 20.46%
  of total direction-aware MFE;
- `entry_delay_15m_sl1p5_tr1p5_be1p0`: avg PL 1.02%, sum PL 72.68%,
  captures 19.69% of total direction-aware MFE;
- `fixed_sl2p5_tr1p5_be1p0`: avg PL 0.98%, sum PL 69.78%, captures 18.18%
  of total direction-aware MFE;
- `hold_8h_no_stop`: avg PL 2.20%, sum PL 156.03%, captures 40.65% of total
  direction-aware MFE.

## Interpretation

The apparent contradiction comes from the definition of event movement. The
rebuilt dataset marks events by peak/maximum absolute movement inside the
window, while a trade can only realize a path-dependent exit price.

In this sample, the average 8h peak movement is around 6%, but the average 8h
close-style result is only about 2.2%. The top managed strategies exit much
earlier on trailing, breakeven, or stop logic, with average exit time around
180-191 minutes. As a result, they capture only about one fifth of the total
direction-aware maximum favorable excursion.

This points to a strategy/exit-design problem more than to the absence of
movement in the events.
