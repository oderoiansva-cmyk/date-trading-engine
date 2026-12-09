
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

PILOT_SYMBOLS = [
    "1HZ25V",
    "1HZ50V",
    "1HZ75V",
    "1HZ90V",
    "BOOM300N",
    "JD100",
    "JD75",
    "RDBEAR",
    "R_25",
    "R_50"
]

WINDOW_SECONDS = 24 * 60 * 60
WINDOW_CHUNK_SECONDS = 15 * 60

REQUEST_TICK_LIMIT = 5000

# The previous pilot repeatedly received exactly 2,000 records.
# Treat that observed ceiling as a possible truncation signal.
OBSERVED_RESPONSE_CEILING = 2000

REQUEST_TIMEOUT = 30
REQUEST_PAUSE = 0.25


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


def validate_window(
    prices,
    times,
    symbol,
    start_epoch,
    end_epoch
):
    if len(prices) != len(times):
        raise ValueError(
            f"{symbol}: price/time arrays are misaligned."
        )

    records = []

    for timestamp, price in zip(times, prices):
        timestamp = int(timestamp)
        price = float(price)

        if not start_epoch <= timestamp <= end_epoch:
            raise ValueError(
                f"{symbol}: timestamp outside requested window: "
                f"{timestamp}"
            )

        if not math.isfinite(price) or price <= 0:
            raise ValueError(
                f"{symbol}: invalid tick price at {timestamp}."
            )

        records.append((timestamp, price))

    if any(
        records[i][0] > records[i + 1][0]
        for i in range(len(records) - 1)
    ):
        raise ValueError(
            f"{symbol}: timestamps are not chronological."
        )

    return records


def interval_metrics(timestamps):
    intervals = [
        timestamps[i] - timestamps[i - 1]
        for i in range(1, len(timestamps))
    ]

    positive_intervals = [
        value for value in intervals if value > 0
    ]

    counts = Counter(intervals)

    if positive_intervals:
        typical_interval = Counter(
            positive_intervals
        ).most_common(1)[0][0]

        # Diagnostic threshold only; not a claim about
        # Deriv service guarantees or market behaviour.
        gap_threshold = max(
            5,
            typical_interval * 3
        )

        large_gaps = [
            value for value in positive_intervals
            if value > gap_threshold
        ]
    else:
        typical_interval = None
        gap_threshold = None
        large_gaps = []

    return {
        "interval_counts_seconds": {
            str(key): value
            for key, value in sorted(counts.items())
        },
        "minimum_interval_seconds": (
            min(intervals) if intervals else None
        ),
        "maximum_interval_seconds": (
            max(intervals) if intervals else None
        ),
        "typical_positive_interval_seconds": typical_interval,
        "large_gap_threshold_seconds": gap_threshold,
        "large_gap_count": len(large_gaps),
        "large_gap_examples_seconds": large_gaps[:20]
    }


def collect_symbol(client, symbol, start_epoch, end_epoch):
    combined = []
    window_reports = []
    errors = []

    cursor = start_epoch
    windows_requested = 0
    windows_succeeded = 0
    windows_at_limit = 0

    while cursor <= end_epoch:
        window_end = min(
            cursor + WINDOW_CHUNK_SECONDS - 1,
            end_epoch
        )

        request = {
            "ticks_history": symbol,
            "start": cursor,
            "end": str(window_end),
            "count": REQUEST_TICK_LIMIT,
            "style": "ticks"
        }

        windows_requested += 1

        try:
            response = client.request(request)

            history = response.get("history", {})
            prices = history.get("prices", [])
            times = history.get("times", [])

            records = validate_window(
                prices,
                times,
                symbol,
                cursor,
                window_end
            )

            combined.extend(records)

            if len(records) >= OBSERVED_RESPONSE_CEILING:
                windows_at_limit += 1

                message = (
                    "Response reached the previously observed "
                    "2,000-record ceiling. Possible truncation."
                )

                errors.append({
                    "start_epoch": cursor,
                    "end_epoch": window_end,
                    "error_type": "PossibleResponseTruncation",
                    "error": message
                })

                window_status = "POSSIBLE_CAP"

            else:
                windows_succeeded += 1
                window_status = "SUCCESS"

            window_timestamps = [
                item[0] for item in records
            ]

            window_reports.append({
                "start_epoch": cursor,
                "end_epoch": window_end,
                "start_utc": iso_utc(cursor),
                "end_utc": iso_utc(window_end),
                "ticks_returned": len(records),
                "first_tick_epoch": (
                    window_timestamps[0]
                    if window_timestamps else None
                ),
                "last_tick_epoch": (
                    window_timestamps[-1]
                    if window_timestamps else None
                ),
                "maximum_internal_gap_seconds": (
                    max(
                        (
                            window_timestamps[i]
                            - window_timestamps[i - 1]
                            for i in range(
                                1, len(window_timestamps)
                            )
                        ),
                        default=None
                    )
                ),
                "status": window_status
            })

            log(
                f"{symbol}: window {windows_requested} | "
                f"{iso_utc(cursor)} to {iso_utc(window_end)} | "
                f"{len(records)} ticks | {window_status}"
            )

        except Exception as error:
            errors.append({
                "start_epoch": cursor,
                "end_epoch": window_end,
                "error_type": type(error).__name__,
                "error": str(error)
            })

            window_reports.append({
                "start_epoch": cursor,
                "end_epoch": window_end,
                "start_utc": iso_utc(cursor),
                "end_utc": iso_utc(window_end),
                "ticks_returned": None,
                "status": "FAILED"
            })

            log(f"{symbol}: window failed: {error}")

        cursor = window_end + 1
        time.sleep(REQUEST_PAUSE)

    # Preserve all tick records, including multiple ticks
    # that may legitimately share the same timestamp.
    timestamps = [item[0] for item in combined]

    metrics = interval_metrics(timestamps)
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

    all_windows_succeeded = (
        windows_succeeded == windows_requested
        and windows_requested > 0
        and windows_at_limit == 0
    )

    no_large_gaps = (
        metrics["large_gap_count"] == 0
    )

    if not all_windows_succeeded:
        status = "INCOMPLETE"
    elif not no_large_gaps:
        status = "REVIEW_GAPS"
    else:
        status = "NO_CAP_NO_LARGE_GAPS"

    result = {
        "symbol": symbol,
        "status": status,
        "windows_requested": windows_requested,
        "windows_succeeded": windows_succeeded,
        "windows_at_limit": windows_at_limit,
        "window_errors": errors,
        "window_reports": window_reports,
        "requested_start_epoch": start_epoch,
        "requested_end_epoch": end_epoch,
        "requested_start_utc": iso_utc(start_epoch),
        "requested_end_utc": iso_utc(end_epoch),
        "first_tick_epoch": (
            timestamps[0] if timestamps else None
        ),
        "last_tick_epoch": (
            timestamps[-1] if timestamps else None
        ),
        "first_tick_utc": (
            iso_utc(timestamps[0]) if timestamps else None
        ),
        "last_tick_utc": (
            iso_utc(timestamps[-1]) if timestamps else None
        ),
        "observed_span_seconds": duration_seconds,
        "stored_tick_records": len(combined),
        "unique_timestamp_count": len(timestamp_counts),
        "duplicate_timestamp_records": (
            duplicate_timestamp_records
        ),
        **metrics,
        "raw_csv_bytes": len(raw_csv),
        "compressed_csv_bytes": len(compressed_csv),
        "estimated_30_day_raw_bytes": len(raw_csv) * 30,
        "estimated_30_day_compressed_bytes": (
            len(compressed_csv) * 30
        ),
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
        "window_chunk_seconds": WINDOW_CHUNK_SECONDS,
        "windows_per_symbol": (
            WINDOW_SECONDS // WINDOW_CHUNK_SECONDS
        ),
        "request_tick_limit": REQUEST_TICK_LIMIT,
        "observed_response_ceiling": (
            OBSERVED_RESPONSE_CEILING
        ),
        "authenticated": False,
        "trading_enabled": False,
        "results": [],
        "errors": []
    }

    try:
        client.connect()

        time_response = client.request({"time": 1})
        server_epoch = int(time_response["time"])

        end_epoch = server_epoch - 1
        start_epoch = end_epoch - WINDOW_SECONDS + 1

        summary["deriv_server_time"] = server_epoch
        summary["deriv_server_time_utc"] = iso_utc(
            server_epoch
        )
        summary["window_start_epoch"] = start_epoch
        summary["window_end_epoch"] = end_epoch
        summary["window_start_utc"] = iso_utc(start_epoch)
        summary["window_end_utc"] = iso_utc(end_epoch)

        for symbol in PILOT_SYMBOLS:
            log(f"Starting historical tick pilot: {symbol}")

            try:
                result = collect_symbol(
                    client,
                    symbol,
                    start_epoch,
                    end_epoch
                )

                summary["results"].append(result)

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

    summary["symbols_without_detected_gaps_or_caps"] = sum(
        1 for item in summary["results"]
        if item["status"] == "NO_CAP_NO_LARGE_GAPS"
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
        json.dump(
            summary,
            file,
            indent=2,
            allow_nan=False
        )

    fields = [
        "symbol",
        "status",
        "windows_requested",
        "windows_succeeded",
        "windows_at_limit",
        "stored_tick_records",
        "unique_timestamp_count",
        "duplicate_timestamp_records",
        "observed_span_seconds",
        "maximum_interval_seconds",
        "typical_positive_interval_seconds",
        "large_gap_threshold_seconds",
        "large_gap_count",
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
        or any(
            item["status"] == "INCOMPLETE"
            for item in summary["results"]
        )
        or len(summary["results"]) != len(PILOT_SYMBOLS)
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
