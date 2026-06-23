"""Safe Bybit Demo/Testnet connector for pipeline strategy signals.

This connector deliberately does not support live mainnet trading. API keys are
read only from environment variables:

  BYBIT_API_KEY
  BYBIT_API_SECRET

Use `--env demo` for Bybit Demo Trading (`https://api-demo.bybit.com`) or
`--env testnet` for Testnet (`https://api-testnet.bybit.com`).
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from news_pipeline_storage import DEFAULT_DB_PATH, connect


HOSTS = {
    "demo": "https://api-demo.bybit.com",
    "testnet": "https://api-testnet.bybit.com",
}


def credentials_required() -> tuple[str, str]:
    api_key = os.environ.get("BYBIT_API_KEY", "").strip()
    api_secret = os.environ.get("BYBIT_API_SECRET", "").strip()
    if not api_key or not api_secret:
        raise RuntimeError("Set BYBIT_API_KEY and BYBIT_API_SECRET in the current terminal session.")
    return api_key, api_secret


def sign_payload(timestamp: str, api_key: str, recv_window: str, payload: str, api_secret: str) -> str:
    raw = f"{timestamp}{api_key}{recv_window}{payload}"
    return hmac.new(api_secret.encode("utf-8"), raw.encode("utf-8"), hashlib.sha256).hexdigest()


def bybit_request(
    env: str,
    method: str,
    path: str,
    params: dict[str, Any] | None = None,
    body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    api_key, api_secret = credentials_required()
    recv_window = "5000"
    timestamp = str(int(time.time() * 1000))
    host = HOSTS[env]
    params = params or {}
    body = body or {}

    if method.upper() == "GET":
        query = urlencode(sorted((key, str(value)) for key, value in params.items() if value is not None))
        payload = query
        url = f"{host}{path}" + (f"?{query}" if query else "")
        data = None
    else:
        payload = json.dumps(body, separators=(",", ":"), ensure_ascii=False)
        url = f"{host}{path}"
        data = payload.encode("utf-8")

    signature = sign_payload(timestamp, api_key, recv_window, payload, api_secret)
    headers = {
        "X-BAPI-API-KEY": api_key,
        "X-BAPI-TIMESTAMP": timestamp,
        "X-BAPI-RECV-WINDOW": recv_window,
        "X-BAPI-SIGN": signature,
        "Content-Type": "application/json",
    }
    request = Request(url, data=data, headers=headers, method=method.upper())
    with urlopen(request, timeout=30) as response:
        result = json.loads(response.read().decode("utf-8"))
    if int(result.get("retCode", -1)) != 0:
        raise RuntimeError(f"Bybit error: {json.dumps(result, ensure_ascii=False)}")
    return result


def pending_signals(db_path: str | Path, limit: int) -> list[dict[str, Any]]:
    with connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT
                ss.id AS strategy_signal_id,
                ss.strategy_id,
                ss.direction,
                ss.planned_entry_time_utc,
                ss.llm_confidence,
                ce.event_title,
                nn.source_name,
                nn.canonical_url
            FROM strategy_signals ss
            JOIN candidate_events ce ON ce.id = ss.candidate_event_id
            JOIN normalized_news nn ON nn.id = ce.normalized_news_id
            WHERE ss.status IN ('paper_pending', 'paper_closed')
              AND ce.status = 'accepted_quality'
            ORDER BY ss.planned_entry_time_utc DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]


def order_payload_from_signal(signal: dict[str, Any], qty: str, category: str, symbol: str) -> dict[str, Any]:
    side = "Buy" if signal["direction"].upper() == "LONG" else "Sell"
    return {
        "category": category,
        "symbol": symbol,
        "side": side,
        "orderType": "Market",
        "qty": qty,
        "timeInForce": "IOC",
        "orderLinkId": f"llm-{signal['strategy_signal_id']}-{int(time.time())}"[:36],
    }


def cmd_wallet(args: argparse.Namespace) -> None:
    result = bybit_request(args.env, "GET", "/v5/account/wallet-balance", params={"accountType": "UNIFIED"})
    print(json.dumps(result, ensure_ascii=False, indent=2))


def cmd_positions(args: argparse.Namespace) -> None:
    result = bybit_request(args.env, "GET", "/v5/position/list", params={"category": args.category, "symbol": args.symbol})
    print(json.dumps(result, ensure_ascii=False, indent=2))


def cmd_dry_run_signals(args: argparse.Namespace) -> None:
    signals = pending_signals(args.db, args.limit)
    output = [
        {
            "signal": signal,
            "order_payload": order_payload_from_signal(signal, args.qty, args.category, args.symbol),
        }
        for signal in signals
    ]
    print(json.dumps(output, ensure_ascii=False, indent=2))


def cmd_submit_signal(args: argparse.Namespace) -> None:
    if not args.confirm_demo_order:
        raise RuntimeError("Refusing to submit. Add --confirm-demo-order to place a demo/testnet order.")
    signals = [signal for signal in pending_signals(args.db, 100) if int(signal["strategy_signal_id"]) == args.signal_id]
    if not signals:
        raise RuntimeError(f"Signal id not found or not eligible: {args.signal_id}")
    payload = order_payload_from_signal(signals[0], args.qty, args.category, args.symbol)
    result = bybit_request(args.env, "POST", "/v5/order/create", body=payload)
    print(json.dumps({"signal": signals[0], "order_payload": payload, "bybit_result": result}, ensure_ascii=False, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--env", choices=sorted(HOSTS), default="demo")
    sub = parser.add_subparsers(dest="command", required=True)

    wallet = sub.add_parser("wallet")
    wallet.set_defaults(func=cmd_wallet)

    positions = sub.add_parser("positions")
    positions.add_argument("--category", default="linear")
    positions.add_argument("--symbol", default="BTCUSDT")
    positions.set_defaults(func=cmd_positions)

    dry = sub.add_parser("dry-run-signals")
    dry.add_argument("--db", default=DEFAULT_DB_PATH)
    dry.add_argument("--limit", type=int, default=10)
    dry.add_argument("--category", default="linear")
    dry.add_argument("--symbol", default="BTCUSDT")
    dry.add_argument("--qty", default="0.001")
    dry.set_defaults(func=cmd_dry_run_signals)

    submit = sub.add_parser("submit-signal")
    submit.add_argument("--db", default=DEFAULT_DB_PATH)
    submit.add_argument("--signal-id", type=int, required=True)
    submit.add_argument("--category", default="linear")
    submit.add_argument("--symbol", default="BTCUSDT")
    submit.add_argument("--qty", default="0.001")
    submit.add_argument("--confirm-demo-order", action="store_true")
    submit.set_defaults(func=cmd_submit_signal)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
