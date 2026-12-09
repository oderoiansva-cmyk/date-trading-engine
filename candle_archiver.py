
import csv
import glob
import json
import math
import os
import re
import time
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


def log(message):
    print(message, flush=True)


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

    def request(self, payload):
        self.req_id += 1
        request_id = self.req_id
        payload["req_id"] = request_id
        self.ws.send(json.dumps(payload))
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


def validate_candles(candles):
    if not isinstance(candles, list):
        raise ValueError("Candle response is not a list.")

    validated = []
    previous = None

    for candle in candles:
        epoch = int(candle["epoch"])

        values = {
            key: float(candle[key])
            for key in ("open", "high", "low", "close")
        }

        if epoch <= 0:
            raise ValueError(
                f"Invalid candle epoch: {epoch}"
            )

        # Candle timestamps may have an instrument-specific
        # offset. Require consistent 60-second spacing instead
        # of requiring epoch % 60 == 0.
        if previous is not None:
            difference = epoch - previous

            if (
                difference <= 0
                or difference % GRANULARITY != 0
            ):
                raise ValueError(
                    "Candle timestamps are not strictly "
                    "increasing in valid 60-second intervals."
                )

        if not all(
            math.isfinite(value) and value > 0
            for value in values.values()
        ):
            raise ValueError(
                f"Invalid OHLC price at epoch {epoch}"
            )

        if values["high"] < max(
            values["open"],
            values["close"],
            values["low"]
        ):
            raise ValueError(
                f"Invalid high at epoch {epoch}"
            )

        if values["low"] > min(
            values["open"],
            values["close"],
            values["high"]
        ):
            raise ValueError(
                f"Invalid low at epoch {epoch}"
            )

        validated.append({
            "epoch": epoch,
            **values
        })

        previous = epoch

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
        directory = os.path.join(
            ARCHIVE_ROOT, month
        )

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
                    "epoch",
                    "open",
                    "high",
                    "low",
                    "close"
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
        "symbols_discovered": 0,
        "symbols_processed": 0,
        "candles_returned": 0,
        "candles_written": 0,
        "symbols_with_new_candles": 0,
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
                last_epoch = latest_archived_epoch(
                    symbol
                )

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
                    request["start"] = (
                        last_epoch + GRANULARITY
                    )

                response = client.request(request)

                candles = validate_candles(
                    response.get("candles", [])
                )

                # A candle is closed only when its complete
                # duration has elapsed according to Deriv time.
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
                summary["candles_returned"] += len(
                    candles
                )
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
                summary["errors"].append({
                    "symbol": symbol,
                    "error": str(error)
                })

                log(
                    f"[{index}/{len(candidates)}] "
                    f"{symbol}: ERROR: {error}"
                )

            time.sleep(REQUEST_PAUSE)

    finally:
        client.close()

    report_path = (
        "reports/candle_archive_latest.json"
    )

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
