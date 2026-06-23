# GitHub Export Notes

Подготовленная папка для выгрузки:

`VKR_BTC_github_ready_2026-06-23`

## Что включено

- Основной Python-код исследования и симуляций.
- Прототип новостного pipeline и demo/testnet Bybit-коннектор.
- Конфигурация стратегий.
- Ключевые Excel/JSON результаты из `runtime_outputs`.
- Word-версия ВКР.
- Схемы для презентации.

## Что сознательно исключено

- `__pycache__/`.
- `vkr_extracted/` - технический извлеченный текст ВКР.
- `runtime_outputs/browser_profiles/` - браузерные профили и потенциальные cookies.
- `runtime_outputs/btc_news_pipeline.sqlite` - рабочая SQLite-БД.
- Большие candle-cache JSON.
- TruthSocial/Trump экспериментальные файлы и collector scripts, так как они не являются основной частью зафиксированной текстовой версии ВКР.
- `PIPELINE_SESSION_CHECKPOINT.md` и `WORKING_COPY_2026-06-12.md`, так как они содержат локальные пути и рабочие заметки.

## Проверено перед выгрузкой

- Захардкоженные API-ключи не обнаружены.
- Bybit и Anthropic ключи в коде читаются из переменных окружения.
- Явные разговорные артефакты в выбранных `.py`/`.md` файлах не обнаружены.
