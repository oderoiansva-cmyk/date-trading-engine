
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
        log("Connecting to Deriv public API...")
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

        deadline = time.time() + REQUEST_TIMEOUT

        while time.time() < deadline:
            try:
                response = json.loads(self.ws.recv())

                if response.get("error"):
                    raise RuntimeError(
                        response["error"].get(
                            "message", "Unknown Deriv API error"
                        )
                    )

                if response.get("req_id") == req_id:
                    return response

            except websocket.WebSocketTimeoutException:
                continue

        raise TimeoutError(
            f"Timed out waiting for request {req_id}"
        )

    def get_active_symbols(self):
        response = self.request({
            "active_symbols": "full"
        })

        symbols = response.get("active_symbols", [])

        if not symbols:
            raise RuntimeError("No active symbols returned.")

        log(f"Active symbols received: {len(symbols)}")
        return symbols

    @staticmethod
    def get_symbol_code(item):
        # Current Deriv API field, with legacy fallback.
        return (
            item.get("underlying_symbol")
            or item.get("symbol")
        )

    @staticmethod
    def get_display_name(item):
        return (
            item.get("underlying_symbol_name")
            or item.get("display_name")
            or item.get("underlying_symbol")
            or item.get("symbol")
            or "Unknown"
        )

    @staticmethod
    def is_synthetic(item):
        market = str(item.get("market", "")).lower()
        subgroup = str(item.get("subgroup", "")).lower()
        submarket = str(item.get("submarket", "")).lower()
        name = DerivScanner.get_display_name(item).lower()

        return (
            "synthetic" in market
            or "synthetic" in subgroup
            or "synthetic" in submarket
            or "volatility" in name
            or "boom" in name
            or "crash" in name
            or "step" in name
            or "range" in name
        )

    def get_contracts(self, symbol):
        response = self.request({
            "contracts_for": symbol
        })

        contract_data = response.get("contracts_for", {})
        return contract_data.get("available", [])

    def get_history(self, symbol):
        response = self.request({
            "ticks_history": symbol,
            "count": HISTORY_COUNT,
            "end": "latest",
            "style": "ticks"
        })

        history = response.get("history", {})

        return (
            history.get("prices", []),
            history.get("times", [])
        )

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
                response = json.loads(self.ws.recv())

                if response.get("error"):
                    log(
                        f"Live error for {symbol}: "
                        f"{response['error'].get('message')}"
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
    log("PHASE 1 - PUBLIC MARKET DATA")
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

        log(
            f"Synthetic candidates identified: "
            f"{len(synthetic_symbols)}"
        )

        synthetic_symbols = synthetic_symbols[:MAX_SYMBOLS]

        for index, item in enumerate(synthetic_symbols, start=1):

            symbol = scanner.get_symbol_code(item)
            name = scanner.get_display_name(item)

            log("")
            log(
                f"[{index}/{len(synthetic_symbols)}] "
                f"Processing {name} ({symbol})"
            )

            record = {
                "symbol": symbol,
                "display_name": name,
                "market": item.get("market"),
                "subgroup": item.get("subgroup"),
                "submarket": item.get("submarket"),
                "exchange_is_open": item.get("exchange_is_open"),
                "contracts": [],
                "history_count": 0,
                "first_price": None,
                "latest_price": None,
                "live_samples": [],
                "status": "started"
            }

            # Record every candidate, even if a scan fails.
            results["symbols"].append(record)

            if not symbol:
                record["status"] = "error"
                record["error"] = (
                    "No underlying_symbol or legacy symbol field found."
                )
                log("Skipped: symbol code is missing.")
                continue

            try:
                contracts = scanner.get_contracts(symbol)

                record["contracts"] = [
                    {
                        "contract_type": contract.get("contract_type"),
                        "contract_category": contract.get(
                            "contract_category"
                        ),
                        "contract_display": contract.get(
                            "contract_display"
                        )
                    }
                    for contract in contracts
                ]

                log(
                    f"Available contracts: {len(contracts)}"
                )

                prices, times = scanner.get_history(symbol)

                record["history_count"] = len(prices)

                if prices:
                    record["first_price"] = prices[0]
                    record["latest_price"] = prices[-1]

                record["history_times"] = times
                record["status"] = "success"

                log(
                    f"Historical ticks received: {len(prices)}"
                )

            except Exception as error:
                record["status"] = "error"
                record["error"] = str(error)
                log(f"Scan failed: {error}")

            time.sleep(0.4)

        successful = [
            item for item in results["symbols"]
            if item["status"] == "success"
        ]

        failed = [
            item for item in results["symbols"]
            if item["status"] == "error"
        ]

        log("")
        log("Starting live-price checks...")

        for record in successful[:LIVE_SAMPLE_SYMBOLS]:

            try:
                samples = scanner.get_live_sample(
                    record["symbol"]
                )

                record["live_samples"] = samples

                log(
                    f"{record['symbol']}: "
                    f"{len(samples)} live samples"
                )

            except Exception as error:
                record["live_sample_error"] = str(error)
                log(
                    f"Live sample failed: {error}"
                )

        results["summary"] = {
            "active_symbols_received": len(all_symbols),
            "synthetic_candidates": len(synthetic_symbols),
            "successful_scans": len(successful),
            "failed_scans": len(failed),
            "recorded_candidates": len(results["symbols"])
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

        fields = [
            "symbol",
            "display_name",
            "market",
            "subgroup",
            "submarket",
            "history_count",
            "first_price",
            "latest_price",
            "status",
            "error"
        ]

        writer = csv.DictWriter(
            file,
            fieldnames=fields
        )

        writer.writeheader()

        for item in results["symbols"]:
            writer.writerow({
                field: item.get(field)
                for field in fields
            })

    log("")
    log("======================================")
    log("MARKET DISCOVERY FINISHED")
    log("======================================")
    log(f"Summary: {results.get('summary', {})}")
    log(f"JSON report: {json_path}")
    log(f"CSV report: {csv_path}")

    if results.get("fatal_error"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
