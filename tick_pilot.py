
import csv
import gzip
import io
import json
import math
import os
import time
from collections import Counter
from datetime import datetime, timezone

import websocket


WS_URL = "wss://api.derivws.com/trading/v1/options/ws/public"

PILOT_SYMBOLS = ["1HZ25V", "R_25"]

WINDOW_SECONDS = 24 * 60 * 60
BATCH_SIZE = 2000
MAX_PAGES_PER_SYMBOL = 250

REQUEST_TIMEOUT = 30
REQUEST_PAUSE = 0.4


def log(message):
    print(message, flush=True)


def iso_utc(epoch):
    return datetime.fromtimestamp(
        int(epoch), timezone.utc
    ).isoformat()


class DerivClient:
    def __init__(self):
        self.ws = None
        self.req_id = 0

    def connect(self):
        self.ws = websocket.create_connection(
            WS_URL,
            timeout=REQUEST_TIMEOUT
        )

    def close(self):
        if self.ws:
            self.ws.close()
            self.ws = None

    def request(self, payload):
        self.req_id += 1
        request_id = self.req_id

        request = dict(payload)
        request["req_id"] = request_id

        self.ws.send(json.dumps(request))
        deadline = time.time() + REQUEST_TIMEOUT

        while time.time() < deadline:
            try:
                response = json.loads(self.ws.recv())
            except websocket.WebSocketTimeoutException:
                continue

            if response.get("req_id") != request_id:
                continue

            if response.get("error"):
                raise RuntimeError(
                    response["error"].get(
                        "message", "Deriv API error"
                    )
                )

            return response

        raise TimeoutError(
            f"Deriv request {request_id} timed out"
        )


def find_overlap(older, newer):
    maximum = min(len(older), len(newer))

    for size in range(maximum, 0, -1):
        if older[-size:] == newer[:size]:
            return size

    return 0


def validate_page(prices, times, symbol, start_epoch, end_epoch):
    if len(prices) != len(times):
        raise ValueError(
            f"{symbol}: price/time arrays are misaligned."
        )

    page = []

    for timestamp, price in zip(times, prices):
        timestamp = int(timestamp)
        price = float(price)

        if timestamp < start_epoch or timestamp > end_epoch:
            raise ValueError(
                f"{symbol}: timestamp outside requested window: "
                f"{timestamp}"
            )

        if not math.isfinite(price) or price <= 0:
            raise ValueError(
                f"{symbol}: invalid tick price at {timestamp}."
            )

        page.append((timestamp, price))

    if any(
        page[i][0] > page[i + 1][0]
        for i in range(len(page) - 1)
    ):
        raise ValueError(
            f"{symbol}: timestamps are not chronological."
        )

    return page


def collect_symbol(client, symbol, start_epoch, end_epoch):
    combined = []
    cursor = end_epoch

    pages_fetched = 0
    api_ticks_received = 0
    overlap_ticks_removed = 0

    window_complete = False
    completion_reason = None
    pagination_error = None

    while pages_fetched < MAX_PAGES_PER_SYMBOL:
        request = {
            "ticks_history": symbol,
            "start": start_epoch,
            "end": str(cursor),
            "count": BATCH_SIZE,
            "style": "ticks"
        }

        response = client.request(request)

        history = response.get("history", {})
        prices = history.get("prices", [])
        times = history.get("times", [])

        pages_fetched += 1
        api_ticks_received += len(prices)

        page = validate_page(
            prices,
            times,
            symbol,
            start_epoch,
            cursor
        )

        if not page:
            window_complete = True
            completion_reason = "No more ticks returned in requested window."
            break

        if not combined:
            combined = page
        else:
            overlap = find_overlap(page, combined)

            if overlap:
                overlap_ticks_removed += overlap
                new_records = page[:-overlap]
            else:
                new_records = page

            if not new_records:
                pagination_error = (
                    "Pagination did not move to older records. "
                    "Collection stopped rather than risk losing ticks."
                )
                break

            if new_records[-1][0] >= combined[0][0]:
                pagination_error = (
                    "Older page did not move backwards in time. "
                    "Collection stopped to protect data integrity."
                )
                break

            combined = new_records + combined

        oldest_epoch = page[0][0]

        log(
            f"{symbol}: page {pages_fetched} | "
            f"{len(page)} received | "
            f"{len(combined)} accumulated"
        )

        if oldest_epoch <= start_epoch:
            window_complete = True
            completion_reason = "Requested start boundary reached."
            break

        if len(page) < BATCH_SIZE:
            window_complete = True
            completion_reason = (
                "API returned fewer than the requested page limit."
            )
            break

        cursor = oldest_epoch
        time.sleep(REQUEST_PAUSE)

    if (
        not window_complete
        and pagination_error is None
        and pages_fetched >= MAX_PAGES_PER_SYMBOL
    ):
        pagination_error = "Maximum page limit reached."

    timestamps = [item[0] for item in combined]
    prices = [item[1] for item in combined]

    intervals = [
        timestamps[i] - timestamps[i - 1]
        for i in range(1, len(timestamps))
    ]

    interval_counts = Counter(intervals)

    timestamp_counts = Counter(timestamps)
    duplicate_timestamp_records = sum(
        count - 1
        for count in timestamp_counts.values()
        if count > 1
    )

    csv_buffer = io.StringIO(newline="")
    writer = csv.writer(
        csv_buffer,
        lineterminator="\n"
    )

    writer.writerow(["epoch", "price"])

    for timestamp, price in combined:
        writer.writerow([timestamp, repr(price)])

    raw_csv = csv_buffer.getvalue().encode("utf-8")
    compressed_csv = gzip.compress(
        raw_csv,
        compresslevel=9,
        mtime=0
    )

    os.makedirs(
        "reports/tick_pilot_data",
        exist_ok=True
    )

    output_path = (
        f"reports/tick_pilot_data/{symbol}.csv.gz"
    )

    with open(output_path, "wb") as file:
        file.write(compressed_csv)

    duration_seconds = (
        timestamps[-1] - timestamps[0]
        if len(timestamps) > 1
        else 0
    )

    result = {
        "symbol": symbol,
        "status": (
            "COMPLETE"
            if window_complete and pagination_error is None
            else "INCOMPLETE"
        ),
        "window_complete": window_complete,
        "completion_reason": completion_reason,
        "pagination_error": pagination_error,
        "requested_start_epoch": start_epoch,
        "requested_end_epoch": end_epoch,
        "requested_start_utc": iso_utc(start_epoch),
        "requested_end_utc": iso_utc(end_epoch),
        "first_tick_epoch": timestamps[0] if timestamps else None,
        "last_tick_epoch": timestamps[-1] if timestamps else None,
        "first_tick_utc": iso_utc(timestamps[0]) if timestamps else None,
        "last_tick_utc": iso_utc(timestamps[-1]) if timestamps else None,
        "observed_span_seconds": duration_seconds,
        "pages_fetched": pages_fetched,
        "api_ticks_received": api_ticks_received,
        "overlap_ticks_removed": overlap_ticks_removed,
        "stored_tick_records": len(combined),
        "unique_timestamp_count": len(timestamp_counts),
        "duplicate_timestamp_records": duplicate_timestamp_records,
        "interval_counts_seconds": {
            str(key): value
            for key, value in sorted(interval_counts.items())
        },
        "minimum_interval_seconds": min(intervals) if intervals else None,
        "maximum_interval_seconds": max(intervals) if intervals else None,
        "raw_csv_bytes": len(raw_csv),
        "compressed_csv_bytes": len(compressed_csv),
        "estimated_30_day_raw_bytes": len(raw_csv) * 30,
        "estimated_30_day_compressed_bytes": len(compressed_csv) * 30,
        "data_file": output_path
    }

    return result


def main():
    os.makedirs("reports", exist_ok=True)

    client = DerivClient()

    summary = {
        "engine": "D.A.T.E. Historical Tick Storage Pilot",
        "endpoint": WS_URL,
        "generated_at_utc": datetime.now(
            timezone.utc
        ).isoformat(),
        "pilot_symbols": PILOT_SYMBOLS,
        "requested_window_seconds": WINDOW_SECONDS,
        "batch_size": BATCH_SIZE,
        "authenticated": False,
        "trading_enabled": False,
        "results": [],
        "errors": []
    }

    try:
        client.connect()

        time_response = client.request({"time": 1})
        server_epoch = int(time_response["time"])

        end_epoch = server_epoch
        start_epoch = end_epoch - WINDOW_SECONDS

        summary["deriv_server_time"] = server_epoch
        summary["deriv_server_time_utc"] = iso_utc(server_epoch)
        summary["window_start_epoch"] = start_epoch
        summary["window_end_epoch"] = end_epoch
        summary["window_start_utc"] = iso_utc(start_epoch)
        summary["window_end_utc"] = iso_utc(end_epoch)

        for symbol in PILOT_SYMBOLS:
            log(f"Starting 24-hour history collection: {symbol}")

            try:
                result = collect_symbol(
                    client,
                    symbol,
                    start_epoch,
                    end_epoch
                )

                summary["results"].append(result)

                log(
                    f"{symbol}: {result['status']} | "
                    f"Ticks: {result['stored_tick_records']} | "
                    f"Compressed bytes: "
                    f"{result['compressed_csv_bytes']}"
                )

            except Exception as error:
                summary["errors"].append({
                    "symbol": symbol,
                    "error_type": type(error).__name__,
                    "error": str(error)
                })

    except Exception as error:
        summary["fatal_error"] = str(error)

    finally:
        client.close()

    summary["symbols_completed"] = sum(
        1 for item in summary["results"]
        if item["status"] == "COMPLETE"
    )

    summary["total_tick_records"] = sum(
        item["stored_tick_records"]
        for item in summary["results"]
    )

    summary["total_raw_csv_bytes"] = sum(
        item["raw_csv_bytes"]
        for item in summary["results"]
    )

    summary["total_compressed_csv_bytes"] = sum(
        item["compressed_csv_bytes"]
        for item in summary["results"]
    )

    with open(
        "reports/tick_pilot_summary.json",
        "w",
        encoding="utf-8"
    ) as file:
        json.dump(summary, file, indent=2, allow_nan=False)

    fields = [
        "symbol",
        "status",
        "window_complete",
        "stored_tick_records",
        "unique_timestamp_count",
        "duplicate_timestamp_records",
        "observed_span_seconds",
        "pages_fetched",
        "raw_csv_bytes",
        "compressed_csv_bytes",
        "estimated_30_day_raw_bytes",
        "estimated_30_day_compressed_bytes"
    ]

    with open(
        "reports/tick_pilot_symbols.csv",
        "w",
        newline="",
        encoding="utf-8"
    ) as file:
        writer = csv.DictWriter(
            file,
            fieldnames=fields
        )
        writer.writeheader()

        for item in summary["results"]:
            writer.writerow({
                key: item.get(key)
                for key in fields
            })

    log("======================================")
    log("TICK STORAGE PILOT SUMMARY")
    log(json.dumps(summary, indent=2))
    log("Authenticated: False")
    log("Trading enabled: False")

    if (
        summary.get("fatal_error")
        or summary["errors"]
        or summary["symbols_completed"] != len(PILOT_SYMBOLS)
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
