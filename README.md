# VKR_BTC

Проект ВКР по исследованию реакции BTC на новостные и макроэкономические события, построению датасета событий и симуляции торговых стратегий с правилами риск-менеджмента.

## Состав проекта

- `btc_event_variants_builder.py` - построение вариантов датасета событий BTC по историческим свечам.
- `enrich_btc_event_sources.py` - обогащение событий источниками новостей.
- `btc_news_event_risk_experiment.py`, `btc_compare_timeframe_experiments.py`, `simulate_linked_events_1m_15m.py` - симуляции стратегий на 15m и 1m свечах.
- `news_pipeline_*.py` - прототип TO-BE конвейера: сбор новостей, нормализация, LLM-оценка, генерация сигналов и paper-trade учет.
- `bybit_demo_connector.py` - безопасный demo/testnet-коннектор Bybit; live mainnet намеренно не поддерживается.
- `runtime_outputs/` - ключевые Excel/JSON отчеты и результаты экспериментов.
- `runtime_outputs/btc_news_pipeline.sqlite` - SQLite-БД прототипа pipeline.
- `presentation_assets/` - схемы для презентации.

## Ключевые данные

Основной зафиксированный датасет:

`runtime_outputs/btc_events_variant_2_recommended_multihorizon_enriched_sources.xlsx`

В исторических симуляциях использовались события с привязанным источником новости. Для сравнения исполнения тестировались 15-минутные и минутные свечи, так как минутные данные точнее отражают порядок срабатывания stop-loss, trailing stop и breakeven внутри новостного движения.

## Основные стратегии

- `entry_delay_30m_sl1p5_tr1p5_be1p0`
- `trailing3p0_sl1p5_be1p0`
- `fixed_sl3p0_tr1p5_be1p0`
- `baseline_sl0p7_tr1p5_be1p0`

## Безопасность

В репозиторий не включены API-ключи, `.env`, browser profiles, cookies, большие candle-cache файлы и экспериментальные TruthSocial-артефакты.

Для запуска LLM/Bybit demo-модулей ключи должны передаваться только через переменные окружения.
