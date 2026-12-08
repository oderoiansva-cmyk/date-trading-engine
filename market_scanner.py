
import csv
import json
import os
import time
from datetime import datetime, timezone

import websocket


WS_URL = "wss://api.derivws.com/trading/v1/options/ws/public"

HISTORY_COUNT = 100
MAX_SYMBOLS = 60
LIVE_SAMPLE_SYMBOLS = 3
LIVE_SAMPLE_SECONDS = 8
REQUEST_TIMEOUT = 20


def log(message):
    print(message, flush=True)


class DerivScanner:
    def __init__(self):
        self.ws = None
        self.request_id = 0

    def connect(self):
        log("Connecting to Deriv public market-data API...")
        self.ws = websocket.create_connection(
            WS_URL,
            timeout=REQUEST_TIMEOUT
        )
        log("Connected successfully.")

    def close(self):
        if self.ws:
            self.ws.close()
            log("Connection closed.")

    def next_id(self):
        self.request_id += 1
        return self.request_id

    def request(self, payload):
        req_id = self.next_id()
        payload["req_id"] = req_id

        self.ws.send(json.dumps(payload))
        log(f"Request sent: {list(payload.keys())[0]}")

        deadline = time.time() + REQUEST_TIMEOUT

        while time.time() < deadline:
            try:
                raw = self.ws.recv()
                response = json.loads(raw)

                if response.get("error"):
                    raise RuntimeError(
                        response["error"].get("message", str(response["error"]))
                    )

                if response.get("req_id") == req_id:
                    return response

            except websocket.WebSocketTimeoutException:
                continue

        raise TimeoutError(
            f"No response received for request ID {req_id}"
        )

    def get_active_symbols(self):
        response = self.request({
            "active_symbols": "full"
        })

        symbols = response.get("active_symbols", [])

        if not symbols:
            raise RuntimeError("Deriv returned no active symbols.")

        log(f"Active symbols received: {len(symbols)}")
        return symbols

    def is_synthetic(self, symbol):
        market = str(symbol.get("market", "")).lower()
        submarket = str(symbol.get("submarket", "")).lower()
        display = str(symbol.get("display_name", "")).lower()

        return (
            "synthetic" in market
            or "synthetic" in submarket
            or "volatility" in display
            or "boom" in display
            or "crash" in display
            or "step" in display
            or "range" in display
        )

    def get_contracts(self, symbol):
        response = self.request({
            "contracts_for": symbol
        })

        contracts = response.get("contracts_for", {})
        return contracts.get("available", [])

    def get_history(self, symbol):
        response = self.request({
            "ticks_history": symbol,
            "count": HISTORY_COUNT,
            "end": "latest",
            "style": "ticks"
        })

        history = response.get("history", {})
        prices = history.get("prices", [])
        times = history.get("times", [])

        return prices, times

    def get_live_sample(self, symbol):
        req_id = self.next_id()

        self.ws.send(json.dumps({
            "ticks": symbol,
            "subscribe": 1,
            "req_id": req_id
        }))

        deadline = time.time() + LIVE_SAMPLE_SECONDS
        samples = []

        while time.time() < deadline:
            try:
                raw = self.ws.recv()
                response = json.loads(raw)

                if response.get("error"):
                    log(
                        f"Live sample error for {symbol}: "
                        f"{response['error'].get('message', 'Unknown error')}"
                    )
                    break

                if response.get("msg_type") == "tick":
                    tick = response.get("tick", {})

                    if tick.get("symbol") == symbol:
                        samples.append({
                            "quote": tick.get("quote"),
                            "epoch": tick.get("epoch")
                        })

            except websocket.WebSocketTimeoutException:
                continue

        return samples


def main():
    log("======================================")
    log("D.A.T.E. MARKET DISCOVERY ENGINE")
    log("PHASE 1 - PUBLIC MARKET DATA ONLY")
    log("======================================")

    scanner = DerivScanner()
    os.makedirs("reports", exist_ok=True)

    results = {
        "engine": "D.A.T.E. Phase 1 Market Discovery",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "endpoint": WS_URL,
        "authenticated": False,
        "trading_enabled": False,
        "symbols": []
    }

    try:
        scanner.connect()

        all_symbols = scanner.get_active_symbols()

        synthetic_symbols = [
            item for item in all_symbols
            if scanner.is_synthetic(item)
        ]

        log(f"Synthetic candidates identified: {len(synthetic_symbols)}")

        synthetic_symbols = synthetic_symbols[:MAX_SYMBOLS]

        for index, item in enumerate(synthetic_symbols, start=1):
            symbol = item.get("symbol")
            name = item.get("display_name", symbol)

            if not symbol:
                continue

            log("")
            log(f"[{index}/{len(synthetic_symbols)}] Scanning {name} ({symbol})")

            record = {
                "symbol": symbol,
                "display_name": name,
                "market": item.get("market"),
                "submarket": item.get("submarket"),
                "exchange_is_open": item.get("exchange_is_open"),
                "contracts": [],
                "history_count": 0,
                "first_price": None,
                "latest_price": None,
                "live_samples": [],
                "status": "started"
            }

            try:
                contracts = scanner.get_contracts(symbol)

                record["contracts"] = [
                    {
                        "contract_type": contract.get("contract_type"),
                        "contract_category": contract.get("contract_category"),
                        "contract_display": contract.get("contract_display")
                    }
                    for contract in contracts
                ]

                log(f"Available contract types: {len(contracts)}")

                prices, times = scanner.get_history(symbol)

                record["history_count"] = len(prices)

                if prices:
                    record["first_price"] = prices[0]
                    record["latest_price"] = prices[-1]

                record["history_times"] = times
                record["status"] = "success"

                log(f"Historical ticks received: {len(prices)}")

            except Exception as error:
                record["status"] = "error"
                record["error"] = str(error)
                log(f"Symbol scan failed: {error}")

            results["symbols"].append(record)

            time.sleep(0.4)

        successful = [
            item for item in results["symbols"]
            if item["status"] == "success"
        ]

        log("")
        log("Starting brief live-price checks...")

        for record in successful[:LIVE_SAMPLE_SYMBOLS]:
            symbol = record["symbol"]

            try:
                samples = scanner.get_live_sample(symbol)
                record["live_samples"] = samples
                log(f"{symbol}: received {len(samples)} live samples")

            except Exception as error:
                record["live_sample_error"] = str(error)
                log(f"{symbol}: live sample failed: {error}")

        results["summary"] = {
            "active_symbols_received": len(all_symbols),
            "synthetic_candidates": len(synthetic_symbols),
            "successful_scans": len(successful),
            "failed_scans": len(results["symbols"]) - len(successful)
        }

    except Exception as error:
        results["fatal_error"] = str(error)
        log(f"FATAL ERROR: {error}")

    finally:
        scanner.close()

    json_path = "reports/market_discovery_latest.json"
    csv_path = "reports/market_discovery_latest.csv"

    with open(json_path, "w", encoding="utf-8") as file:
        json.dump(results, file, indent=2)

    with open(csv_path, "w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(
            file,
            fieldnames=[
                "symbol",
                "display_name",
                "market",
                "submarket",
                "history_count",
                "first_price",
                "latest_price",
                "status"
            ]
        )

        writer.writeheader()

        for item in results["symbols"]:
            writer.writerow({
                key: item.get(key)
                for key in writer.fieldnames
            })

    log("")
    log("======================================")
    log("MARKET DISCOVERY FINISHED")
    log("======================================")
    log(f"JSON report: {json_path}")
    log(f"CSV report: {csv_path}")
    log(f"Summary: {results.get('summary', {})}")

    if results.get("fatal_error"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
