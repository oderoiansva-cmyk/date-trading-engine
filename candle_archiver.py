
import csv
import glob
import json
import math
import os
import re
import time
from collections import Counter
from datetime import datetime, timezone

import websocket

WS_URL = "wss://api.derivws.com/trading/v1/options/ws/public"
ARCHIVE_ROOT = os.environ.get("DATE_ARCHIVE_ROOT", "data")

GRANULARITY = 60
INITIAL_CANDLE_COUNT = 1500
MAX_CANDLES_PER_SYMBOL = 1500
REQUEST_TIMEOUT = 30
REQUEST_PAUSE = 0.35
MAX_SYMBOLS = 60

DIAGNOSTIC_SYMBOL = "WLDXAU"
MAX_IRREGULAR_EXAMPLES = 30


def log(message):
    print(message, flush=True)


def iso_utc(epoch):
    if epoch is None:
        return None
    return datetime.fromtimestamp(
        int(epoch), timezone.utc
    ).isoformat()


class DerivClient:
    def __init__(self):
        self.ws = None
        self.req_id = 0

    def connect(self):
        self.ws = websocket.create_connection(
            WS_URL, timeout=REQUEST_TIMEOUT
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


def is_synthetic(item):
    labels = " ".join(
        str(item.get(key, ""))
        for key in ("market", "subgroup", "submarket")
    ).lower()

    name = str(
        item.get("display_name")
        or item.get("underlying_symbol_name")
        or ""
    ).lower()

    return (
        "synthetic" in labels
        or any(
            term in name
            for term in (
                "volatility", "boom", "crash", "step", "range"
            )
        )
    )


def safe_symbol(symbol):
    value = re.sub(
        r"[^A-Za-z0-9_-]", "_", str(symbol)
    )

    if not value:
        raise ValueError("Empty symbol cannot be archived.")

    return value


def latest_archived_epoch(symbol):
    pattern = os.path.join(
        ARCHIVE_ROOT, "*", f"{safe_symbol(symbol)}.csv"
    )

    latest = None

    for path in sorted(glob.glob(pattern)):
        with open(
            path, "r", newline="", encoding="utf-8"
        ) as file:
            for row in csv.DictReader(file):
                epoch = int(row["epoch"])

                if latest is None or epoch > latest:
                    latest = epoch

    return latest


def build_candle_request(symbol, last_epoch, server_epoch):
    """
    Preserve the existing request method for every instrument
    except WLDXAU.

    WLDXAU uses explicit historical start/end boundaries.
    Requests are limited to at most 1,500 minutes per run.
    """

    if symbol != DIAGNOSTIC_SYMBOL:
        request = {
            "ticks_history": symbol,
            "style": "candles",
            "granularity": GRANULARITY,
            "end": "latest",
            "count": (
                MAX_CANDLES_PER_SYMBOL
                if last_epoch is not None
                else INITIAL_CANDLE_COUNT
            )
        }

        if last_epoch is not None:
            request["start"] = last_epoch + GRANULARITY

        return request

    # Use complete minute boundaries for WLDXAU.
    end_epoch = (
        server_epoch // GRANULARITY
    ) * GRANULARITY

    if last_epoch is None:
        # First WLDXAU collection: last 1,500 minutes.
        start_epoch = (
            end_epoch
            - INITIAL_CANDLE_COUNT * GRANULARITY
        )
    else:
        # Incremental WLDXAU collection.
        start_epoch = last_epoch + GRANULARITY

    if start_epoch >= end_epoch:
        return None

    # Limit each request to at most 1,500 minutes.
    maximum_end = (
        start_epoch
        + MAX_CANDLES_PER_SYMBOL * GRANULARITY
    )

    end_epoch = min(end_epoch, maximum_end)

    return {
        "ticks_history": symbol,
        "style": "candles",
        "granularity": GRANULARITY,
        "start": start_epoch,
        "end": end_epoch
    }


def inspect_timestamp_sequence(candles, symbol):
    if not isinstance(candles, list):
        raise ValueError(
            f"{symbol}: candle response is not a list."
        )

    epochs = []
    malformed = []

    for index, candle in enumerate(candles):
        try:
            epochs.append(int(candle["epoch"]))
        except (KeyError, TypeError, ValueError):
            malformed.append({
                "response_index": index,
                "candle": candle
            })
            epochs.append(None)

    intervals = []
    irregular = []
    interval_counts = Counter()

    duplicate_count = 0
    backward_count = 0
    non_multiple_count = 0
    long_gap_examples = []

    previous_epoch = None
    previous_index = None

    for index, epoch in enumerate(epochs):
        if epoch is None:
            continue

        if previous_epoch is not None:
            difference = epoch - previous_epoch
            interval_counts[str(difference)] += 1
            intervals.append(difference)

            item = {
                "previous_response_index": previous_index,
                "response_index": index,
                "previous_epoch": previous_epoch,
                "current_epoch": epoch,
                "previous_time_utc": iso_utc(previous_epoch),
                "current_time_utc": iso_utc(epoch),
                "difference_seconds": difference
            }

            if difference == 0:
                duplicate_count += 1

            if difference < 0:
                backward_count += 1

            if difference <= 0 or difference % GRANULARITY != 0:
                non_multiple_count += 1

                if len(irregular) < MAX_IRREGULAR_EXAMPLES:
                    irregular.append(item)

            if difference > GRANULARITY:
                previous_candle = candles[previous_index]
                current_candle = candles[index]

                next_candle = (
                    candles[index + 1]
                    if index + 1 < len(candles)
                    else None
                )

                long_gap_examples.append({
                    **item,
                    "previous_candle_raw": previous_candle,
                    "current_candle_raw": current_candle,
                    "next_candle_raw": next_candle
                })

        previous_epoch = epoch
        previous_index = index

    positive_intervals = [
        value for value in intervals if value > 0
    ]

    first_two_candles = [
        {
            "response_index": index,
            "candle_raw": candles[index]
        }
        for index in range(min(2, len(candles)))
    ]

    return {
        "symbol": symbol,
        "response_candle_count": len(candles),
        "valid_epoch_count": sum(
            value is not None for value in epochs
        ),
        "malformed_epoch_count": len(malformed),
        "interval_count": len(intervals),
        "interval_frequency_seconds": dict(
            sorted(
                interval_counts.items(),
                key=lambda item: int(item[0])
            )
        ),
        "expected_interval_seconds": GRANULARITY,
        "expected_60_second_interval_count": (
            interval_counts.get(str(GRANULARITY), 0)
        ),
        "irregular_interval_count": non_multiple_count,
        "duplicate_timestamp_count": duplicate_count,
        "backward_timestamp_count": backward_count,
        "minimum_positive_interval_seconds": (
            min(positive_intervals)
            if positive_intervals else None
        ),
        "maximum_positive_interval_seconds": (
            max(positive_intervals)
            if positive_intervals else None
        ),
        "first_response_epoch": next(
            (value for value in epochs if value is not None),
            None
        ),
        "first_response_time_utc": next(
            (
                iso_utc(value)
                for value in epochs if value is not None
            ),
            None
        ),
        "last_response_epoch": next(
            (
                value for value in reversed(epochs)
                if value is not None
            ),
            None
        ),
        "last_response_time_utc": next(
            (
                iso_utc(value)
                for value in reversed(epochs)
                if value is not None
            ),
            None
        ),
        "first_two_candles_raw": first_two_candles,
        "irregular_interval_examples": irregular,
        "long_gap_count": len(long_gap_examples),
        "long_gap_examples": long_gap_examples[:10],
        "malformed_epoch_examples": malformed[:10]
    }


def validate_candles(candles, symbol):
    if not isinstance(candles, list):
        raise ValueError(
            f"{symbol}: candle response is not a list."
        )

    validated = []
    previous = None

    for index, candle in enumerate(candles):
        epoch = int(candle["epoch"])

        values = {
            key: float(candle[key])
            for key in ("open", "high", "low", "close")
        }

        if epoch <= 0:
            raise ValueError(
                f"{symbol}: invalid candle epoch {epoch} "
                f"at response index {index}."
            )

        if previous is not None:
            difference = epoch - previous["epoch"]

            if (
                difference <= 0
                or difference % GRANULARITY != 0
            ):
                diagnostic = {
                    "symbol": symbol,
                    "failure": "timestamp_interval_validation",
                    "response_index": index,
                    "previous_response_index": index - 1,
                    "previous_epoch": previous["epoch"],
                    "current_epoch": epoch,
                    "difference_seconds": difference,
                    "required_interval": (
                        "positive multiple of 60 seconds"
                    ),
                    "difference_remainder_seconds": (
                        difference % GRANULARITY
                    )
                }

                raise ValueError(
                    "CANDLE TIMESTAMP VALIDATION: "
                    + json.dumps(diagnostic, sort_keys=True)
                )

        if not all(
            math.isfinite(value) and value > 0
            for value in values.values()
        ):
            raise ValueError(
                f"{symbol}: invalid OHLC price at epoch {epoch}"
            )

        if values["high"] < max(
            values["open"],
            values["close"],
            values["low"]
        ):
            raise ValueError(
                f"{symbol}: invalid high at epoch {epoch}"
            )

        if values["low"] > min(
            values["open"],
            values["close"],
            values["high"]
        ):
            raise ValueError(
                f"{symbol}: invalid low at epoch {epoch}"
            )

        validated.append({
            "epoch": epoch,
            **values
        })

        previous = {"epoch": epoch}

    return validated


def append_candles(symbol, candles):
    if not candles:
        return 0

    grouped = {}

    for candle in candles:
        month = datetime.fromtimestamp(
            candle["epoch"], timezone.utc
        ).strftime("%Y-%m")

        grouped.setdefault(month, []).append(candle)

    written = 0

    for month, month_candles in sorted(grouped.items()):
        directory = os.path.join(ARCHIVE_ROOT, month)
        os.makedirs(directory, exist_ok=True)

        path = os.path.join(
            directory, f"{safe_symbol(symbol)}.csv"
        )

        needs_header = (
            not os.path.exists(path)
            or os.path.getsize(path) == 0
        )

        with open(
            path, "a", newline="", encoding="utf-8"
        ) as file:
            writer = csv.DictWriter(
                file,
                fieldnames=[
                    "epoch", "open", "high", "low", "close"
                ]
            )

            if needs_header:
                writer.writeheader()

            writer.writerows(month_candles)

        written += len(month_candles)

    return written


def main():
    os.makedirs(ARCHIVE_ROOT, exist_ok=True)
    os.makedirs("reports", exist_ok=True)

    client = DerivClient()

    summary = {
        "engine": "D.A.T.E. Incremental Candle Archive",
        "generated_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "endpoint": WS_URL,
        "granularity_seconds": GRANULARITY,
        "authenticated": False,
        "trading_enabled": False,
        "wldxau_request_method": (
            "explicit historical start/end boundaries"
        ),
        "wldxau_max_candles_per_request": (
            MAX_CANDLES_PER_SYMBOL
        ),
        "wldxau_validation_changed": False,
        "symbols_discovered": 0,
        "symbols_processed": 0,
        "candles_returned": 0,
        "candles_written": 0,
        "symbols_with_new_candles": 0,
        "timestamp_diagnostics": [],
        "errors": []
    }

    log("========================================")
    log("D.A.T.E. INCREMENTAL CANDLE ARCHIVER")
    log("========================================")

    try:
        client.connect()

        time_response = client.request({"time": 1})
        server_epoch = int(time_response["time"])

        summary["deriv_server_time"] = server_epoch
        summary["deriv_server_time_utc"] = iso_utc(
            server_epoch
        )

        active_response = client.request(
            {"active_symbols": "full"}
        )

        active = active_response.get(
            "active_symbols", []
        )

        candidates = []
        seen = set()

        for item in active:
            symbol = (
                item.get("underlying_symbol")
                or item.get("symbol")
            )

            if (
                symbol
                and symbol not in seen
                and is_synthetic(item)
            ):
                seen.add(symbol)
                candidates.append(symbol)

        candidates = candidates[:MAX_SYMBOLS]
        summary["symbols_discovered"] = len(candidates)

        log(f"Deriv server time: {server_epoch}")
        log(
            "Synthetic instruments selected: "
            f"{len(candidates)}"
        )

        for index, symbol in enumerate(
            candidates, start=1
        ):
            try:
                last_epoch = latest_archived_epoch(symbol)

                request = build_candle_request(
                    symbol,
                    last_epoch,
                    server_epoch
                )

                if request is None:
                    log(
                        f"[{index}/{len(candidates)}] "
                        f"{symbol}: no new historical range."
                    )
                    summary["symbols_processed"] += 1
                    time.sleep(REQUEST_PAUSE)
                    continue

                response = client.request(request)
                raw_candles = response.get("candles", [])

                if symbol == DIAGNOSTIC_SYMBOL:
                    diagnostic = inspect_timestamp_sequence(
                        raw_candles, symbol
                    )

                    diagnostic["request"] = request
                    diagnostic["last_archived_epoch"] = last_epoch

                    summary["timestamp_diagnostics"].append(
                        diagnostic
                    )

                    log(
                        "FULL TIMESTAMP SEQUENCE DIAGNOSTIC: "
                        + json.dumps(
                            diagnostic, sort_keys=True
                        )
                    )

                try:
                    candles = validate_candles(
                        raw_candles, symbol
                    )

                except Exception as validation_error:
                    detail = {
                        "symbol": symbol,
                        "error_type": type(
                            validation_error
                        ).__name__,
                        "error": str(validation_error),
                        "last_archived_epoch": last_epoch,
                        "request": request,
                        "raw_candles_returned": len(raw_candles)
                    }

                    summary["errors"].append(detail)

                    log(
                        f"[{index}/{len(candidates)}] "
                        f"{symbol}: VALIDATION ERROR"
                    )
                    log(
                        "VALIDATION DETAIL: "
                        + json.dumps(detail, sort_keys=True)
                    )

                    time.sleep(REQUEST_PAUSE)
                    continue

                eligible = [
                    candle for candle in candles
                    if (
                        candle["epoch"] + GRANULARITY
                        <= server_epoch
                    )
                    and (
                        last_epoch is None
                        or candle["epoch"] > last_epoch
                    )
                ]

                written = append_candles(
                    symbol, eligible
                )

                summary["symbols_processed"] += 1
                summary["candles_returned"] += len(candles)
                summary["candles_written"] += written

                if written:
                    summary[
                        "symbols_with_new_candles"
                    ] += 1

                log(
                    f"[{index}/{len(candidates)}] "
                    f"{symbol}: {len(candles)} returned; "
                    f"{written} archived"
                )

            except Exception as error:
                detail = {
                    "symbol": symbol,
                    "error_type": type(error).__name__,
                    "error": str(error)
                }

                summary["errors"].append(detail)

                log(
                    f"[{index}/{len(candidates)}] "
                    f"{symbol}: ERROR: {error}"
                )

            time.sleep(REQUEST_PAUSE)

    finally:
        client.close()

    report_path = "reports/candle_archive_latest.json"

    with open(
        report_path, "w", encoding="utf-8"
    ) as file:
        json.dump(summary, file, indent=2)

    log("========================================")
    log("ARCHIVE COLLECTION SUMMARY")
    log(json.dumps(summary, indent=2))
    log("Trading enabled: False")

    if summary["symbols_processed"] == 0:
        raise SystemExit(
            "No instruments were successfully processed."
        )


if __name__ == "__main__":
    main()
