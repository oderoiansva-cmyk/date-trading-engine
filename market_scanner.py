
import csv
import json
import os
import time
from datetime import datetime, timezone

import websocket

WS_URL = "wss://api.derivws.com/trading/v1/options/ws/public"

# Historical collection settings
HISTORY_COUNT = 5000
HISTORY_BATCH_SIZE = 2000
MAX_HISTORY_PAGES = 10
PAGE_REQUEST_PAUSE = 0.4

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

    @staticmethod
    def find_overlap(older, newer):
        """
        Find matching records shared by the end of an older
        page and the beginning of a newer page.
        """
        maximum = min(len(older), len(newer))

        for size in range(maximum, 0, -1):
            if older[-size:] == newer[:size]:
                return size

        return 0

    def get_history(self, symbol):
        """
        Collect historical ticks in batches.

        The first request retrieves the latest available ticks.
        Subsequent requests move backwards using the oldest
        timestamp from the previous batch.
        """

        combined = []
        end_cursor = "latest"
        pages_fetched = 0
        last_boundary = None

        while (
            len(combined) < HISTORY_COUNT
            and pages_fetched < MAX_HISTORY_PAGES
        ):

            response = self.request({
                "ticks_history": symbol,
                "count": HISTORY_BATCH_SIZE,
                "end": str(end_cursor),
                "style": "ticks"
            })

            history = response.get("history", {})
            prices = history.get("prices", [])
            times = history.get("times", [])

            pages_fetched += 1

            if not prices or not times:
                log(
                    f"History ended for {symbol}: "
                    "no more records returned."
                )
                break

            if len(prices) != len(times):
                raise RuntimeError(
                    f"Misaligned history arrays for {symbol}: "
                    f"{len(prices)} prices, {len(times)} timestamps."
                )

            page = list(zip(times, prices))

            # Deriv history should arrive chronologically.
            page_ordered = all(
                page[i][0] <= page[i + 1][0]
                for i in range(len(page) - 1)
            )

            if not page_ordered:
                raise RuntimeError(
                    f"Unordered timestamps received for {symbol}."
                )

            if not combined:
                combined = page

            else:
                overlap = self.find_overlap(
                    page,
                    combined
                )

                new_records = page[:-overlap] if overlap else page

                # No older records were added. Move the boundary
                # backwards by one second to avoid repeating a page.
                if not new_records:
                    oldest_current = combined[0][0]

                    if oldest_current <= 0:
                        break

                    end_cursor = oldest_current - 1
                    time.sleep(PAGE_REQUEST_PAUSE)
                    continue

                combined = new_records + combined

            oldest_timestamp = page[0][0]

            log(
                f"  History batch {pages_fetched}: "
                f"{len(page)} received | "
                f"{len(combined)} accumulated"
            )

            if len(combined) >= HISTORY_COUNT:
                break

            # Normally use the oldest timestamp inclusively.
            # If the boundary does not move backwards, move
            # one second earlier to guarantee progress.
            if (
                last_boundary is not None
                and oldest_timestamp >= last_boundary
            ):
                end_cursor = last_boundary - 1
            else:
                end_cursor = oldest_timestamp

            last_boundary = oldest_timestamp

            time.sleep(PAGE_REQUEST_PAUSE)

        # Retain the most recent requested number of records.
        if len(combined) > HISTORY_COUNT:
            combined = combined[-HISTORY_COUNT:]

        final_times = [item[0] for item in combined]
        final_prices = [item[1] for item in combined]

        return final_prices, final_times, pages_fetched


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
    log("PHASE 3 - PAGINATED HISTORICAL COLLECTION")
    log("======================================")

    log(f"Target ticks per instrument: {HISTORY_COUNT}")
    log(f"Maximum ticks per batch: {HISTORY_BATCH_SIZE}")

    os.makedirs("reports", exist_ok=True)

    scanner = DerivScanner()

    output = {
        "engine": "D.A.T.E. Market Data Engine",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "endpoint": WS_URL,
        "requested_history_count": HISTORY_COUNT,
        "history_batch_size": HISTORY_BATCH_SIZE,
        "max_history_pages": MAX_HISTORY_PAGES,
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
                "history_batch_size": HISTORY_BATCH_SIZE,
                "history_pages_fetched": 0,
                "history_count": 0,
                "history_complete": False,
                "history_shortfall": HISTORY_COUNT,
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

                prices, times, pages = scanner.get_history(symbol)

                record["history_prices"] = prices
                record["history_times"] = times
                record["history_pages_fetched"] = pages
                record["history_count"] = len(prices)

                record["history_validation"] = validate_history(
                    prices, times
                )

                record["history_complete"] = (
                    len(prices) >= HISTORY_COUNT
                )

                record["history_shortfall"] = max(
                    0,
                    HISTORY_COUNT - len(prices)
                )

                if prices:
                    record["first_price"] = prices[0]
                    record["latest_price"] = prices[-1]

                record["status"] = "success"

                log(
                    f"FINAL: {len(prices)} ticks "
                    f"| Pages: {pages} "
                    f"| Complete: {record['history_complete']}"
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

    complete = [
        item for item in successful
        if item["history_complete"]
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
        "symbols_with_ordered_timestamps": len(ordered),
        "symbols_with_complete_history": len(complete),
        "symbols_below_target": (
            len(successful) - len(complete)
        )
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
        "history_pages_fetched",
        "history_complete",
        "history_shortfall",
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
