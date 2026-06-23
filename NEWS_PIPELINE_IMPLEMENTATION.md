# BTC News Pipeline Implementation Plan

## Decision

Start with the database/storage contract, then connect parsers to it.

A parser without storage quickly becomes a folder of files that is hard to
deduplicate, filter, audit, and backtest. The first production-shaped milestone
is therefore a local storage layer with a clear event funnel:

`raw_news -> normalized_news -> candidate_events -> llm_evaluations -> strategy_signals -> paper_trades`

For local development the current implementation uses SQLite:

`runtime_outputs/btc_news_pipeline.sqlite`

The table structure is intentionally close to the future PostgreSQL service, so
the next server step is migration, not redesign.

## Three Active Strategies

These strategies are stored in `news_pipeline_config.json` and seeded into
`strategy_configs`:

| strategy_id | Entry Delay | SL | Trailing | Breakeven | Max Hold |
|---|---:|---:|---:|---:|---:|
| `entry_delay_30m_sl1p5_tr1p5_be1p0` | 30m | 1.5% | 1.5% | 1.0% | 12h |
| `trailing3p0_sl1p5_be1p0` | 0m | 1.5% | 3.0% | 1.0% | 12h |
| `fixed_sl3p0_tr1p5_be1p0` | 0m | 3.0% | 1.5% | 1.0% | 12h |

In production the system should open paper trades for all three strategies after
an accepted LLM event decision. Exchange API execution stays disabled for now.

## Storage Funnel

### 1. `raw_news`

Temporary raw parser output:

- source
- URL
- title
- publication time in UTC
- fetch time in UTC
- raw payload/text
- duplicate hashes
- stage-1 status

Rejected raw payloads should be cleared after a short retention window.

### 2. `normalized_news`

Clean article/post text after cheap filtering. This is the durable article-level
record used by LLM and later analysis.

### 3. `candidate_events`

Only market-relevant BTC/macro/crypto candidates.

### 4. `llm_evaluations`

LLM result:

- relevance
- direction
- confidence
- event type
- trade/no-trade decision
- reasoning
- similar historical events

### 5. `strategy_signals`

One accepted event creates three planned paper signals, one per active strategy.

### 6. `paper_trades`

Actual paper-trade lifecycle and PnL.

## Memory Control

The database should not keep raw internet noise forever.

Current config:

- rejected raw payload retention: 7 days
- candidate raw payload retention: 30 days
- rejected lightweight log retention: 30 days

Rejected news keeps only lightweight audit fields long term:

- source
- URL
- title
- reject reason
- time

Embeddings and LLM calls should only be created for candidate events, not for
all raw parser items.

## Commands

Initialize local storage:

```powershell
python news_pipeline_storage.py init
```

Check counts:

```powershell
python news_pipeline_storage.py stats
```

Import the current source registry into the `sources` table:

```powershell
python news_pipeline_storage.py import-sources
```

Insert two demo items, one accepted and one rejected:

```powershell
python news_pipeline_storage.py ingest-demo
```

Run retention cleanup:

```powershell
python news_pipeline_storage.py cleanup
```

## Next Implementation Step

Build the parser runner:

1. read active sources from `btc_source_registry_expanded.xlsx` or a seeded
   `sources` table;
2. fetch RSS/API/html posts;
3. call `ingest_raw_news(...)`;
4. record parser health in `source_health`;
5. run continuously by schedule.

After that:

1. add deduplication/canonical URL logic;
2. add LLM evaluation;
3. add historical similarity search against the 900-event dataset;
4. create three paper signals per accepted event;
5. add paper-trade price monitoring.
