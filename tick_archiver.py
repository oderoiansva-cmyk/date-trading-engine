
import csv
import gzip
import io
import json
import math
import os
import time
from datetime import datetime, timezone

import websocket


WS_URL = "wss://api.derivws.com/trading/v1/options/ws/public"

SYMBOLS = [
    "1HZ25V",
    "1HZ50V",
    "1HZ75V",
    "1HZ90V",
    "BOOM300N",
    "JD100",
    "JD75",
    "RDBEAR",
    "R_25",
    "R_50",
]

BOOTSTRAP_SECONDS = 24 * 60 * 60
WINDOW_SECONDS = 15 * 60
MIN_WINDOW_SECONDS = 60

REQUEST_TICK_LIMIT = 5000
OBSERVED_RESPONSE_CEILING = 2000

REQUEST_TIMEOUT = 30
REQUEST_PAUSE = 0.15

ARCHIVE_ROOT = os.environ.get(
    "DATE_TICK_ARCHIVE_ROOT",
    "tick_data"
)

REPORT_PATH = "reports/tick_archive_latest.json"
STATE_PATH = os.path.join(ARCHIVE_ROOT, "state.json")


def log(message):
    print(message, flush=True)


def iso_utc(epoch):
    return datetime.fromtimestamp(
        int(epoch),
        timezone.utc
    ).isoformat()


def load_state():
    if not os.path.exists(STATE_PATH):
        return {"symbols": {}}

    with open(STATE_PATH, "r", encoding="utf-8") as file:
        state = json.load(file)

    if not isinstance(state, dict):
        raise ValueError("Archive state must be a JSON object.")

    symbols = state.get("symbols")

    if not isinstance(symbols, dict):
        raise ValueError("Archive state has no valid symbols object.")

    return state


def save_state(state):
    os.makedirs(ARCHIVE_ROOT, exist_ok=True)

    temporary_path = STATE_PATH + ".tmp"

    with open(
        temporary_path,
        "w",
        encoding="utf-8"
    ) as file:
        json.dump(
            state,
            file,
            indent=2,
            allow_nan=False
        )

    os.replace(temporary_path, STATE_PATH)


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
                        "message",
                        "Deriv API error"
                    )
                )

            return response

        raise TimeoutError(
            f"Request {request_id} timed out."
        )


def validate_records(
    symbol,
    prices,
    times,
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
                f"{symbol}: timestamp outside requested window."
            )

        if not math.isfinite(price) or price <= 0:
            raise ValueError(
                f"{symbol}: invalid price at {timestamp}."
            )

        records.append((timestamp, price))

    for index in range(1, len(records)):
        if records[index][0] < records[index - 1][0]:
            raise ValueError(
                f"{symbol}: timestamps are not chronological."
            )

    return records


def request_window(
    client,
    symbol,
    start_epoch,
    end_epoch
):
    payload = {
        "ticks_history": symbol,
        "start": start_epoch,
        "end": str(end_epoch),
        "count": REQUEST_TICK_LIMIT,
        "style": "ticks"
    }

    response = client.request(payload)

    history = response.get("history", {})

    records = validate_records(
        symbol,
        history.get("prices", []),
        history.get("times", []),
        start_epoch,
        end_epoch
    )

    if len(records) >= OBSERVED_RESPONSE_CEILING:
        duration = end_epoch - start_epoch + 1

        if duration <= MIN_WINDOW_SECONDS:
            raise RuntimeError(
                f"{symbol}: possible response truncation "
                f"persists in a {duration}-second window."
            )

        midpoint = (start_epoch + end_epoch) // 2

        log(
            f"{symbol}: response reached observed ceiling; "
            f"splitting {iso_utc(start_epoch)} to "
            f"{iso_utc(end_epoch)}"
        )

        left = request_window(
            client,
            symbol,
            start_epoch,
            midpoint
        )

        right = request_window(
            client,
            symbol,
            midpoint + 1,
            end_epoch
        )

        return left + right

    return records


def collect_symbol(
    client,
    symbol,
    start_epoch,
    end_epoch
):
    all_records = []
    windows_requested = 0
    cursor = start_epoch

    while cursor <= end_epoch:
        window_end = min(
            cursor + WINDOW_SECONDS - 1,
            end_epoch
        )

        windows_requested += 1

        records = request_window(
            client,
            symbol,
            cursor,
            window_end
        )

        if all_records and records:
            if records[0][0] < all_records[-1][0]:
                raise ValueError(
                    f"{symbol}: chronological order failed "
                    "between collection windows."
                )

        all_records.extend(records)

        log(
            f"{symbol}: window {windows_requested} | "
            f"{iso_utc(cursor)} to {iso_utc(window_end)} | "
            f"{len(records)} records"
        )

        cursor = window_end + 1
        time.sleep(REQUEST_PAUSE)

    return {
        "symbol": symbol,
        "start_epoch": start_epoch,
        "end_epoch": end_epoch,
        "windows_requested": windows_requested,
        "records": all_records
    }


def write_archive_batch(results, generated_epoch):
    rows = []

    for result in results:
        for timestamp, price in result["records"]:
            rows.append((
                result["symbol"],
                timestamp,
                price
            ))

    if not rows:
        return None, 0

    rows.sort(key=lambda item: (item[1], item[0]))

    buffer = io.StringIO(newline="")
    writer = csv.writer(
        buffer,
        lineterminator="\n"
    )

    writer.writerow(["symbol", "epoch", "price"])

    for symbol, timestamp, price in rows:
        writer.writerow([
            symbol,
            timestamp,
            repr(price)
        ])

    compressed = gzip.compress(
        buffer.getvalue().encode("utf-8"),
        compresslevel=9,
        mtime=0
    )

    month = datetime.fromtimestamp(
        generated_epoch,
        timezone.utc
    ).strftime("%Y-%m")

    filename_time = datetime.fromtimestamp(
        generated_epoch,
        timezone.utc
    ).strftime("%Y%m%dT%H%M%SZ")

    output_directory = os.path.join(
        ARCHIVE_ROOT,
        month
    )

    os.makedirs(output_directory, exist_ok=True)

    output_path = os.path.join(
        output_directory,
        f"ticks_{filename_time}.csv.gz"
    )

    if os.path.exists(output_path):
        raise FileExistsError(
            f"Refusing to overwrite archive batch: {output_path}"
        )

    temporary_path = output_path + ".tmp"

    with open(temporary_path, "wb") as file:
        file.write(compressed)

    os.replace(temporary_path, output_path)

    return output_path, len(compressed)


def main():
    os.makedirs("reports", exist_ok=True)
    os.makedirs(ARCHIVE_ROOT, exist_ok=True)

    state = load_state()
    client = DerivClient()

    report = {
        "engine": "D.A.T.E. Persistent Historical Tick Archive",
        "generated_at_utc": datetime.now(
            timezone.utc
        ).isoformat(),
        "endpoint": WS_URL,
        "symbols": SYMBOLS,
        "bootstrap_seconds": BOOTSTRAP_SECONDS,
        "window_seconds": WINDOW_SECONDS,
        "request_tick_limit": REQUEST_TICK_LIMIT,
        "observed_response_ceiling": OBSERVED_RESPONSE_CEILING,
        "authenticated": False,
        "trading_enabled": False,
        "results": [],
        "errors": [],
        "archive_file": None,
        "compressed_bytes": 0
    }

    successful_results = []
    updated_state = dict(state)
    updated_state["symbols"] = dict(state["symbols"])

    try:
        client.connect()

        time_response = client.request({"time": 1})
        server_epoch = int(time_response["time"])

        # Exclude the current server-time second.
        end_epoch = server_epoch - 1

        report["deriv_server_time_utc"] = iso_utc(
            server_epoch
        )

        for symbol in SYMBOLS:
            previous = state["symbols"].get(symbol)

            if previous is None:
                start_epoch = (
                    end_epoch - BOOTSTRAP_SECONDS + 1
                )
                collection_mode = "INITIAL_24H_BOOTSTRAP"
            else:
                start_epoch = int(previous) + 1
                collection_mode = "INCREMENTAL"

            if start_epoch > end_epoch:
                report["results"].append({
                    "symbol": symbol,
                    "status": "NO_NEW_TIME_RANGE",
                    "collection_mode": collection_mode,
                    "records": 0
                })
                continue

            log(
                f"Collecting {symbol}: "
                f"{iso_utc(start_epoch)} to "
                f"{iso_utc(end_epoch)}"
            )

            try:
                result = collect_symbol(
                    client,
                    symbol,
                    start_epoch,
                    end_epoch
                )

                records = result["records"]

                if records:
                    last_timestamp = records[-1][0]

                    updated_state["symbols"][symbol] = (
                        last_timestamp
                    )

                result["collection_mode"] = collection_mode
                result["status"] = "SUCCESS"
                result["record_count"] = len(records)
                result["first_tick_epoch"] = (
                    records[0][0] if records else None
                )
                result["last_tick_epoch"] = (
                    records[-1][0] if records else None
                )

                report["results"].append({
                    key: value
                    for key, value in result.items()
                    if key != "records"
                })

                successful_results.append(result)

            except Exception as error:
                report["errors"].append({
                    "symbol": symbol,
                    "error_type": type(error).__name__,
                    "error": str(error)
                })

                report["results"].append({
                    "symbol": symbol,
                    "status": "FAILED",
                    "collection_mode": collection_mode,
                    "error": str(error)
                })

    except Exception as error:
        report["fatal_error"] = str(error)

    finally:
        client.close()

    # Store all successful symbol batches before updating state.
    # Failed symbols retain their old cursor for a later retry.
    if successful_results:
        try:
            archive_file, compressed_bytes = write_archive_batch(
                successful_results,
                int(time.time())
            )

            report["archive_file"] = archive_file
            report["compressed_bytes"] = compressed_bytes

            save_state(updated_state)

        except Exception as error:
            report["errors"].append({
                "component": "archive_write_or_state",
                "error_type": type(error).__name__,
                "error": str(error)
            })

    report["total_records"] = sum(
        item.get("record_count", 0)
        for item in report["results"]
    )

    report["successful_symbols"] = sum(
        1 for item in report["results"]
        if item.get("status") == "SUCCESS"
    )

    report["failed_symbols"] = sum(
        1 for item in report["results"]
        if item.get("status") == "FAILED"
    )

    report["state_file"] = STATE_PATH

    with open(
        REPORT_PATH,
        "w",
        encoding="utf-8"
    ) as file:
        json.dump(
            report,
            file,
            indent=2,
            allow_nan=False
        )

    log("======================================")
    log("D.A.T.E. TICK ARCHIVE SUMMARY")
    log(json.dumps(report, indent=2))

    if (
        report.get("fatal_error")
        or report["errors"]
        or report["failed_symbols"] > 0
        or report["successful_symbols"] != len(SYMBOLS)
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
