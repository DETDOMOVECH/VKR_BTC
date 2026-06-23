# Linked-Only Duplicate And Elon Audit - 2026-06-13

## Issue Found

The previous trading simulation file used this filter:

`source_url is non-empty`

That was broader than strict linked news. It included:

- `post_factum_source`: 30 rows;
- `linked_source`: 18 rows;
- `generic_source_url`: 10 rows;
- `truthsocial_primary_source_full_price_window`: 13 rows;
- `truthsocial_primary_source_partial_price_window`: 1 row.

So the previous file was a source-url simulation, not a strict linked-only
simulation.

## Duplicate Check

In the broad 72-row simulation, duplicates existed by `source_url +
news_time_utc`:

- Guardian China crackdown: 8 rows;
- CNBC Elon profile Bitcoin article: 4 rows;
- several other duplicate pairs with 2 rows each.

Inside strict `linked_source`, there were 18 rows before dedupe. One duplicate
group remained:

- Guardian China crackdown: 5 rows with the same `source_url + news_time_utc`.

The corrected strict run dedupes by `source_url + news_time_utc`, keeping the
event closest to the news timestamp.

## Corrected Files

Strict linked-only deduped simulation:

`runtime_outputs/linked_source_only_dedup_trading_simulation_1m_15m_2026-06-13.xlsx`

Strict linked-only hourly diagnostics:

`runtime_outputs/top3_strategies_plus_hold8h_1m_hourly_diagnostics_linked_only_2026-06-13.xlsx`

Corrected sample:

- linked-only rows before dedupe: 18;
- linked-only unique news rows after dedupe: 14;
- used on 1m: 14;
- used on 15m: 14;
- duplicate rows dropped: 4;
- non-linked source-quality rows filtered out: 54.

## Corrected 1m Practical Top

On `linked_source` only, deduped:

- `trailing2p5_sl1p5_be1p0`: 14 events, winrate 28.57%, PL sum 12.62%,
  portfolio return 12.45%, profit factor 2.68;
- `trailing3p0_sl1p5_be1p0`: 14 events, winrate 21.43%, PL sum 10.70%,
  portfolio return 10.43%, profit factor 2.43;
- `entry_delay_60m_sl1p5_tr1p5_be1p0`: 14 events, winrate 57.14%, PL sum
  9.48%, portfolio return 9.71%, profit factor 4.16.

The corrected linked-only results are much smaller than the broad 71-event
source-url run, which was inflated by post-factum rows, generic URLs, Trump
rows, and duplicate news links.

## Elon Profile Event

The CNBC Elon profile article appeared four times in the broad simulation:

- rank 1: `post_factum_source`, BULLISH, event time `2021-01-29T07:00:00Z`,
  news time `2021-01-29T10:20:00Z`, dataset peak +17.75%;
- rank 11: `linked_source`, SHORT, event time `2021-01-29T13:00:00Z`, news time
  `2021-01-29T10:20:00Z`, dataset peak -9.30%;
- rank 18: `post_factum_source`, BULLISH;
- rank 22: `post_factum_source`, SHORT.

In strict linked-only mode, only rank 11 remains.

Why the large percentage move does not become large PL:

1. The largest BULLISH move is attached to a post-factum row. Its event time is
   before the article/news time. A real trade at `news_time_utc` cannot capture
   the earlier spike.
2. The strict linked row uses the same article time but maps to the later
   post-spike fade, so its signal is SHORT, not BULLISH.
3. The simulation enters at `news_time_utc` rounded to the next 1m candle:
   `2021-01-29T10:20:00Z`, entry price about 36180.
4. For the strict linked row, 8h no-stop SHORT returns about +2.52%, while the
   absolute intrawindow movement is about 6.50%.
5. Managed strategies exit path-dependently:
   - `trailing2p5_sl1p5_be1p0` exits at breakeven around `10:33`;
   - `trailing3p0_sl1p5_be1p0` also exits at breakeven around `10:33`;
   - `entry_delay_60m_sl1p5_tr1p5_be1p0` enters later at `11:20` and hits SL
     around `11:34`.

The core interpretation is that event movement is measured as a peak/path
movement, while PL is measured at a realizable exit after a specific entry time
and stop/trailing logic. In the Elon/profile example, the big BULLISH move is
mostly not tradable from the linked article timestamp.
