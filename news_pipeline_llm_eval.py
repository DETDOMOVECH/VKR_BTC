"""Evaluate candidate BTC news events with an LLM and historical matches."""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
from datetime import timedelta
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from btc_news_event_12h_backtest import parse_utc, read_xlsx_first_sheet
from news_pipeline_storage import DEFAULT_DB_PATH, connect, iso_dt, parse_utc as parse_db_utc, utc_now
from project_paths import runtime_file


DEFAULT_HISTORY_XLSX = str(runtime_file("btc_events_variant_2_recommended_multihorizon_enriched_sources.xlsx"))
DEFAULT_MODEL = "claude-haiku-4-5-20251001"
ANTHROPIC_MESSAGES_URL = "https://api.anthropic.com/v1/messages"


def tokenize(text: str) -> set[str]:
    words = re.findall(r"[a-zA-Z0-9]{3,}", (text or "").lower())
    stop = {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "are",
        "was",
        "were",
        "has",
        "have",
        "will",
        "its",
        "but",
        "not",
    }
    return {word for word in words if word not in stop}


def similarity(a: str, b: str) -> float:
    left = tokenize(a)
    right = tokenize(b)
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def load_history(path: str | Path) -> list[dict[str, Any]]:
    rows = read_xlsx_first_sheet(Path(path))
    history = []
    for row in rows:
        event = str(row.get("event", "")).strip()
        if not event or event.upper() == "UNKNOWN":
            continue
        history.append(
            {
                "rank": row.get("rank", ""),
                "event_time_utc": row.get("event_time_utc", ""),
                "news_time_utc": row.get("news_time_utc", ""),
                "event": event,
                "event_type": row.get("event_type", ""),
                "source": row.get("source", ""),
                "source_url": row.get("source_url", ""),
                "signal": row.get("signal", ""),
                "move_pct": row.get("move_pct", ""),
            }
        )
    return history


def find_matches(candidate_text: str, history: list[dict[str, Any]], limit: int = 7) -> list[dict[str, Any]]:
    scored = []
    for row in history:
        text = f"{row.get('event', '')} {row.get('event_type', '')} {row.get('source', '')}"
        score = similarity(candidate_text, text)
        if score > 0:
            scored.append((score, row))
    scored.sort(key=lambda item: item[0], reverse=True)
    output = []
    for score, row in scored[:limit]:
        output.append({**row, "similarity_score": round(score, 6)})
    return output


def pending_candidates(conn: sqlite3.Connection, limit: int) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT
            ce.id AS candidate_event_id,
            ce.event_title,
            ce.event_type,
            ce.event_time_utc,
            nn.title,
            nn.text,
            nn.source_name,
            nn.canonical_url,
            nn.published_at_utc,
            nn.market_tags_json
        FROM candidate_events ce
        JOIN normalized_news nn ON nn.id = ce.normalized_news_id
        LEFT JOIN llm_evaluations le ON le.candidate_event_id = ce.id
        WHERE le.id IS NULL
          AND NOT EXISTS (
              SELECT 1
              FROM llm_evaluations le2
              JOIN candidate_events ce2 ON ce2.id = le2.candidate_event_id
              JOIN normalized_news nn2 ON nn2.id = ce2.normalized_news_id
              WHERE nn2.title_hash = nn.title_hash
          )
        ORDER BY ce.event_time_utc DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()


def build_prompt(row: sqlite3.Row, matches: list[dict[str, Any]], active_strategies: list[dict[str, Any]]) -> str:
    strategies = [
        {
            "strategy_id": item["strategy_id"],
            "entry_delay_minutes": item["entry_delay_minutes"],
            "sl_pct": item["sl_pct"],
            "trailing_pct": item["trailing_pct"],
            "breakeven_trigger_pct": item["breakeven_trigger_pct"],
            "max_hold_hours": item["max_hold_hours"],
        }
        for item in active_strategies
    ]
    payload = {
        "new_item": {
            "title": row["title"],
            "text": row["text"][:4000],
            "source": row["source_name"],
            "url": row["canonical_url"],
            "published_at_utc": row["published_at_utc"],
            "market_tags": json.loads(row["market_tags_json"] or "[]"),
        },
        "similar_historical_events": matches,
        "available_strategies": strategies,
    }
    return (
        "You are a crypto macro event classifier for BTC trading research. "
        "Use the new item and similar historical events to decide whether this news could affect BTC. "
        "Return only valid JSON with keys: btc_relevance (0..1), direction (LONG/SHORT/NEUTRAL), "
        "confidence (0..1), should_trade (true/false), event_type, strategy_ids (array), reasoning (short). "
        "Do not invent facts beyond the item.\n\n"
        f"{json.dumps(payload, ensure_ascii=False, indent=2)}"
    )


def extract_json(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, re.S)
        if not match:
            raise
        return json.loads(match.group(0))


def call_anthropic(prompt: str, api_key: str, model: str, max_tokens: int = 900) -> dict[str, Any]:
    body = {
        "model": model,
        "max_tokens": max_tokens,
        "temperature": 0,
        "messages": [{"role": "user", "content": prompt}],
    }
    req = Request(
        ANTHROPIC_MESSAGES_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "content-type": "application/json",
            "anthropic-version": "2023-06-01",
            "x-api-key": api_key,
        },
        method="POST",
    )
    try:
        with urlopen(req, timeout=60) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        raise RuntimeError(f"Anthropic HTTP {exc.code}: {body}") from exc
    text_parts = []
    for item in payload.get("content", []):
        if item.get("type") == "text":
            text_parts.append(item.get("text", ""))
    result_text = "\n".join(text_parts).strip()
    return {"raw_api_response": payload, "parsed": extract_json(result_text), "text": result_text}


def active_strategies(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return [dict(row) for row in conn.execute("SELECT * FROM strategy_configs WHERE active = 1 ORDER BY strategy_id").fetchall()]


def insert_evaluation(
    conn: sqlite3.Connection,
    row: sqlite3.Row,
    model: str,
    llm_result: dict[str, Any],
    matches: list[dict[str, Any]],
    strategies: list[dict[str, Any]],
) -> int:
    parsed = llm_result["parsed"]
    now = utc_now()
    strategy_ids = parsed.get("strategy_ids") if isinstance(parsed.get("strategy_ids"), list) else []
    conn.execute(
        """
        INSERT INTO llm_evaluations (
            candidate_event_id, model, evaluated_at_utc, btc_relevance, direction,
            confidence, should_trade, strategy_mask_json, event_type, reasoning,
            similar_event_ids_json, raw_response_json, created_at_utc
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            row["candidate_event_id"],
            model,
            now,
            float(parsed.get("btc_relevance", 0) or 0),
            str(parsed.get("direction", "NEUTRAL")).upper(),
            float(parsed.get("confidence", 0) or 0),
            int(bool(parsed.get("should_trade", False))),
            json.dumps(strategy_ids, ensure_ascii=False),
            str(parsed.get("event_type", "")),
            str(parsed.get("reasoning", "")),
            json.dumps([match.get("rank") for match in matches], ensure_ascii=False),
            json.dumps(llm_result, ensure_ascii=False),
            now,
        ),
    )
    evaluation_id = int(conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"])
    for match in matches:
        conn.execute(
            """
            INSERT INTO historical_matches (
                candidate_event_id, llm_evaluation_id, historical_rank,
                historical_event_id, historical_event_time_utc, historical_event,
                historical_source_url, historical_signal, similarity_score,
                strategy_results_json, created_at_utc
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                row["candidate_event_id"],
                evaluation_id,
                int(float(match["rank"])) if str(match.get("rank", "")).strip() else None,
                str(match.get("rank", "")),
                match.get("event_time_utc", ""),
                match.get("event", ""),
                match.get("source_url", ""),
                match.get("signal", ""),
                float(match.get("similarity_score", 0) or 0),
                json.dumps({"move_pct": match.get("move_pct", ""), "source": match.get("source", "")}, ensure_ascii=False),
                now,
            ),
        )
    maybe_create_strategy_signals(conn, row, evaluation_id, parsed, strategies)
    conn.commit()
    return evaluation_id


def maybe_create_strategy_signals(
    conn: sqlite3.Connection,
    row: sqlite3.Row,
    evaluation_id: int,
    parsed: dict[str, Any],
    strategies: list[dict[str, Any]],
) -> None:
    direction = str(parsed.get("direction", "NEUTRAL")).upper()
    if not bool(parsed.get("should_trade", False)) or direction not in {"LONG", "SHORT"}:
        return
    confidence = float(parsed.get("confidence", 0) or 0)
    strategy_ids = parsed.get("strategy_ids") if isinstance(parsed.get("strategy_ids"), list) else []
    chosen = [strategy for strategy in strategies if not strategy_ids or strategy["strategy_id"] in strategy_ids]
    event_time = parse_db_utc(row["event_time_utc"])
    if event_time is None:
        return
    now = utc_now()
    for strategy in chosen:
        planned_entry = iso_dt(event_time + timedelta(minutes=int(strategy["entry_delay_minutes"])))
        conn.execute(
            """
            INSERT INTO strategy_signals (
                candidate_event_id, llm_evaluation_id, strategy_id, signal_time_utc,
                planned_entry_time_utc, direction, status, reason, llm_confidence,
                created_at_utc, updated_at_utc
            )
            VALUES (?, ?, ?, ?, ?, ?, 'paper_pending', ?, ?, ?, ?)
            """,
            (
                row["candidate_event_id"],
                evaluation_id,
                strategy["strategy_id"],
                now,
                planned_entry,
                direction,
                str(parsed.get("reasoning", "")),
                confidence,
                now,
                now,
            ),
        )


def dry_run_response(row: sqlite3.Row, matches: list[dict[str, Any]]) -> dict[str, Any]:
    text = f"{row['title']} {row['text']}".lower()
    direction = "NEUTRAL"
    if any(word in text for word in ["hack", "tariff", "ban", "lawsuit", "sec", "inflation"]):
        direction = "SHORT"
    elif any(word in text for word in ["etf", "rate cut", "adoption", "reserve", "bull"]):
        direction = "LONG"
    return {
        "raw_api_response": {"dry_run": True},
        "text": "dry_run",
        "parsed": {
            "btc_relevance": 0.8 if direction != "NEUTRAL" else 0.4,
            "direction": direction,
            "confidence": 0.55 if direction != "NEUTRAL" else 0.25,
            "should_trade": direction != "NEUTRAL",
            "event_type": "dry_run_classification",
            "strategy_ids": [],
            "reasoning": f"Dry-run heuristic. Historical matches: {[m.get('rank') for m in matches[:3]]}",
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=DEFAULT_DB_PATH)
    parser.add_argument("--history-xlsx", default=DEFAULT_HISTORY_XLSX)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--matches", type=int, default=7)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    api_key = os.environ.get("ANTHROPIC_API_KEY", "")
    if not args.dry_run and not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY is required unless --dry-run is used.")

    history = load_history(args.history_xlsx)
    with connect(args.db) as conn:
        strategies = active_strategies(conn)
        rows = pending_candidates(conn, args.limit)
        output = []
        for row in rows:
            candidate_text = f"{row['title']} {row['text']} {row['source_name']}"
            matches = find_matches(candidate_text, history, args.matches)
            if args.dry_run:
                llm_result = dry_run_response(row, matches)
            else:
                prompt = build_prompt(row, matches, strategies)
                llm_result = call_anthropic(prompt, api_key, args.model)
            evaluation_id = insert_evaluation(conn, row, args.model, llm_result, matches, strategies)
            output.append(
                {
                    "candidate_event_id": row["candidate_event_id"],
                    "evaluation_id": evaluation_id,
                    "title": row["title"],
                    "parsed": llm_result["parsed"],
                    "match_ranks": [match.get("rank") for match in matches],
                }
            )
            print(json.dumps(output[-1], ensure_ascii=True), flush=True)
    print(json.dumps({"evaluated": len(output), "items": output}, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
