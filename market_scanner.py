
import csv
import json
import os
import time
from datetime import datetime, timezone

import websocket

WS_URL = "wss://api.derivws.com/trading/v1/options/ws/public"

# Phase 3: deeper historical research
HISTORY_COUNT = 5000

MAX_SYMBOLS = 60
REQUEST_TIMEOUT = 20


def log(message):
    print(message, flush=True)


class DerivScanner:
    def __init__(self):
        self.ws = None
        self.request_id = 0

    def connect(self):
        log("Connecting to Deriv...")
        self.ws = websocket.create_connection(
            WS_URL,
            timeout=REQUEST_TIMEOUT
        )
        log("Deriv connection established.")

    def close(self):
        if self.ws:
            self.ws.close()

    def request(self, payload):
        self.request_id += 1
        req_id = self.request_id
        payload["req_id"] = req_id

        self.ws.send(json.dumps(payload))
        deadline = time.time() + REQUEST_TIMEOUT

        while time.time() < deadline:
            try:
                response = json.loads(self.ws.recv())

                if response.get("error"):
                    raise RuntimeError(
                        response["error"].get(
                            "message", "Deriv API error"
                        )
                    )

                if response.get("req_id") == req_id:
                    return response

            except websocket.WebSocketTimeoutException:
                continue

        raise TimeoutError(f"Request {req_id} timed out")

    @staticmethod
    def symbol_code(item):
        return (
            item.get("underlying_symbol")
            or item.get("symbol")
        )

    @staticmethod
    def display_name(item):
        return (
            item.get("underlying_symbol_name")
            or item.get("display_name")
            or item.get("underlying_symbol")
            or item.get("symbol")
            or "Unknown"
        )

    @staticmethod
    def is_synthetic(item):
        labels = " ".join(
            str(item.get(key, ""))
            for key in ("market", "subgroup", "submarket")
        ).lower()

        name = DerivScanner.display_name(item).lower()

        return (
            "synthetic" in labels
            or any(term in name for term in (
                "volatility", "boom", "crash",
                "step", "range"
            ))
        )

    def get_active_symbols(self):
        response = self.request({
            "active_symbols": "full"
        })
        return response.get("active_symbols", [])

    def get_contracts(self, symbol):
        response = self.request({
            "contracts_for": symbol
        })
        return response.get(
            "contracts_for", {}
        ).get("available", [])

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


def validate_history(prices, times):
    price_count = len(prices)
    time_count = len(times)

    timestamps_ordered = all(
        times[i] <= times[i + 1]
        for i in range(len(times) - 1)
    )

    return {
        "price_count": price_count,
        "time_count": time_count,
        "arrays_aligned": price_count == time_count,
        "timestamps_ordered": timestamps_ordered,
        "duplicate_timestamp_count": (
            len(times) - len(set(times))
            if times else 0
        )
    }


def main():
    log("======================================")
    log("D.A.T.E. MARKET DATA ENGINE")
    log("PHASE 3 - DEEPER HISTORICAL COLLECTION")
    log("======================================")
    log(f"Requested ticks per instrument: {HISTORY_COUNT}")

    os.makedirs("reports", exist_ok=True)

    scanner = DerivScanner()

    output = {
        "engine": "D.A.T.E. Market Data Engine",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "endpoint": WS_URL,
        "requested_history_count": HISTORY_COUNT,
        "authenticated": False,
        "trading_enabled": False,
        "symbols": []
    }

    all_symbols = []
    candidates = []

    try:
        scanner.connect()

        all_symbols = scanner.get_active_symbols()

        candidates = [
            item for item in all_symbols
            if scanner.is_synthetic(item)
        ][:MAX_SYMBOLS]

        log(f"Active symbols: {len(all_symbols)}")
        log(f"Synthetic candidates: {len(candidates)}")

        for index, item in enumerate(candidates, start=1):
            symbol = scanner.symbol_code(item)
            name = scanner.display_name(item)

            log(f"[{index}/{len(candidates)}] {name} ({symbol})")

            record = {
                "symbol": symbol,
                "display_name": name,
                "market": item.get("market"),
                "subgroup": item.get("subgroup"),
                "submarket": item.get("submarket"),
                "contracts": [],
                "requested_history_count": HISTORY_COUNT,
                "history_count": 0,
                "history_prices": [],
                "history_times": [],
                "history_validation": None,
                "first_price": None,
                "latest_price": None,
                "status": "started"
            }

            output["symbols"].append(record)

            if not symbol:
                record["status"] = "error"
                record["error"] = "Missing instrument symbol."
                continue

            try:
                contracts = scanner.get_contracts(symbol)

                record["contracts"] = [
                    {
                        "contract_type": c.get("contract_type"),
                        "contract_category": c.get("contract_category"),
                        "contract_display": c.get("contract_display")
                    }
                    for c in contracts
                ]

                prices, times = scanner.get_history(symbol)

                record["history_prices"] = prices
                record["history_times"] = times
                record["history_count"] = len(prices)

                record["history_validation"] = validate_history(
                    prices, times
                )

                if prices:
                    record["first_price"] = prices[0]
                    record["latest_price"] = prices[-1]

                record["status"] = "success"

                log(
                    f"Prices received: {len(prices)} "
                    f"| Timestamps: {len(times)}"
                )

            except Exception as error:
                record["status"] = "error"
                record["error"] = str(error)
                log(f"Scan error: {error}")

            time.sleep(0.4)

    except Exception as error:
        output["fatal_error"] = str(error)
        log(f"FATAL ERROR: {error}")

    finally:
        scanner.close()

    successful = [
        item for item in output["symbols"]
        if item["status"] == "success"
    ]

    failed = [
        item for item in output["symbols"]
        if item["status"] == "error"
    ]

    aligned = [
        item for item in successful
        if item["history_validation"]["arrays_aligned"]
    ]

    ordered = [
        item for item in successful
        if item["history_validation"]["timestamps_ordered"]
    ]

    output["summary"] = {
        "active_symbols_received": len(all_symbols),
        "synthetic_candidates": len(candidates),
        "successful_scans": len(successful),
        "failed_scans": len(failed),
        "recorded_candidates": len(output["symbols"]),
        "historical_price_count": sum(
            item["history_count"] for item in successful
        ),
        "requested_history_count_per_symbol": HISTORY_COUNT,
        "symbols_with_aligned_arrays": len(aligned),
        "symbols_with_ordered_timestamps": len(ordered)
    }

    with open(
        "reports/market_discovery_latest.json",
        "w",
        encoding="utf-8"
    ) as file:
        json.dump(output, file, indent=2)

    fields = [
        "symbol",
        "display_name",
        "history_count",
        "first_price",
        "latest_price",
        "status",
        "error"
    ]

    with open(
        "reports/market_discovery_latest.csv",
        "w",
        newline="",
        encoding="utf-8"
    ) as file:

        writer = csv.DictWriter(
            file,
            fieldnames=fields
        )
        writer.writeheader()

        for item in output["symbols"]:
            writer.writerow({
                key: item.get(key)
                for key in fields
            })

    log("======================================")
    log("MARKET DATA COLLECTION FINISHED")
    log(f"SUMMARY: {output['summary']}")

    if output.get("fatal_error"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
