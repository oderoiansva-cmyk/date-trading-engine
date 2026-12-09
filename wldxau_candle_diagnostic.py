import json
import os
import time
from collections import Counter
from datetime import datetime, timezone

import websocket

WS_URL = "wss://api.derivws.com/trading/v1/options/ws/public"
SYMBOL = "WLDXAU"
GRANULARITY = 60
REQUEST_TIMEOUT = 30
REPEAT_COUNT = 3
REPEAT_PAUSE_SECONDS = 2

WINDOWS = [
    {
        "name": "boundary_12_15",
        "description": "Investigate the 28-second interval near 12:15 UTC",
        "start": 1796732040,  # 2026-12-08 12:14:00 UTC
        "end": 1796732280,    # 2026-12-08 12:18:00 UTC
    },
    {
        "name": "long_gap_22_00",
        "description": "Investigate the 61-minute gap between 21:59 and 23:00 UTC",
        "start": 1796767020,  # 2026-12-08 21:57:00 UTC
        "end": 1796770980,    # 2026-12-08 23:03:00 UTC
    },
]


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
            f"Deriv request {request_id} timed out"
        )


def analyse_candles(candles):
    if not isinstance(candles, list):
        raise ValueError("Deriv did not return a candle list.")

    epochs = []
    malformed = []

    for index, candle in enumerate(candles):
        try:
            epoch = int(candle["epoch"])
            epochs.append(epoch)
        except (KeyError, TypeError, ValueError):
            epochs.append(None)
            malformed.append({
                "response_index": index,
                "raw_candle": candle
            })

    intervals = []
    irregular = []
    previous_epoch = None
    previous_index = None

    for index, epoch in enumerate(epochs):
        if epoch is None:
            continue

        if previous_epoch is not None:
            difference = epoch - previous_epoch
            intervals.append(difference)

            if difference != GRANULARITY:
                irregular.append({
                    "previous_index": previous_index,
                    "current_index": index,
                    "previous_epoch": previous_epoch,
                    "current_epoch": epoch,
                    "previous_time_utc": iso_utc(previous_epoch),
                    "current_time_utc": iso_utc(epoch),
                    "difference_seconds": difference
                })

        previous_epoch = epoch
        previous_index = index

    frequency = Counter(str(value) for value in intervals)

    return {
        "candle_count": len(candles),
        "valid_epoch_count": sum(
            epoch is not None for epoch in epochs
        ),
        "malformed_epoch_count": len(malformed),
        "interval_count": len(intervals),
        "interval_frequency_seconds": dict(
            sorted(
                frequency.items(),
                key=lambda item: int(item[0])
            )
        ),
        "irregular_interval_count": len(irregular),
        "duplicate_timestamp_count": sum(
            value == 0 for value in intervals
        ),
        "backward_timestamp_count": sum(
            value < 0 for value in intervals
        ),
        "first_epoch": next(
            (value for value in epochs if value is not None),
            None
        ),
        "first_time_utc": next(
            (
                iso_utc(value)
                for value in epochs
                if value is not None
            ),
            None
        ),
        "last_epoch": next(
            (
                value for value in reversed(epochs)
                if value is not None
            ),
            None
        ),
        "last_time_utc": next(
            (
                iso_utc(value)
                for value in reversed(epochs)
                if value is not None
            ),
            None
        ),
        "irregular_intervals": irregular,
        "malformed_examples": malformed[:10],
        "raw_candles": candles
    }


def sequence_signature(candles):
    signature = []

    for candle in candles:
        try:
            signature.append((
                int(candle["epoch"]),
                str(candle["open"]),
                str(candle["high"]),
                str(candle["low"]),
                str(candle["close"])
            ))
        except (KeyError, TypeError, ValueError):
            signature.append(("MALFORMED", repr(candle)))

    return signature


def run_window(client, window):
    results = []

    log("----------------------------------------")
    log(f"WINDOW: {window['name']}")
    log(window["description"])
    log(
        f"Range: {iso_utc(window['start'])} "
        f"to {iso_utc(window['end'])}"
    )

    for attempt in range(1, REPEAT_COUNT + 1):
        payload = {
            "ticks_history": SYMBOL,
            "style": "candles",
            "granularity": GRANULARITY,
            "start": window["start"],
            "end": window["end"]
        }

        log(
            f"{window['name']}: request "
            f"{attempt}/{REPEAT_COUNT}"
        )

        try:
            response = client.request(payload)
            candles = response.get("candles", [])
            analysis = analyse_candles(candles)

            result = {
                "attempt": attempt,
                "status": "success",
                "request": payload,
                "analysis": analysis
            }

            log(
                f"Returned {analysis['candle_count']} candles; "
                f"{analysis['irregular_interval_count']} "
                "irregular intervals."
            )

        except Exception as error:
            result = {
                "attempt": attempt,
                "status": "error",
                "request": payload,
                "error_type": type(error).__name__,
                "error": str(error)
            }

            log(f"Request failed: {error}")

        results.append(result)

        if attempt < REPEAT_COUNT:
            time.sleep(REPEAT_PAUSE_SECONDS)

    successful = [
        result for result in results
        if result["status"] == "success"
    ]

    signatures = [
        sequence_signature(
            result["analysis"]["raw_candles"]
        )
        for result in successful
    ]

    identical = (
        len(signatures) >= 2
        and all(
            signature == signatures[0]
            for signature in signatures[1:]
        )
    )

    return {
        "name": window["name"],
        "description": window["description"],
        "requested_start_epoch": window["start"],
        "requested_start_utc": iso_utc(window["start"]),
        "requested_end_epoch": window["end"],
        "requested_end_utc": iso_utc(window["end"]),
        "repeat_count": REPEAT_COUNT,
        "successful_request_count": len(successful),
        "failed_request_count": (
            REPEAT_COUNT - len(successful)
        ),
        "successful_responses_identical": (
            identical if len(successful) >= 2 else None
        ),
        "responses": results
    }


def main():
    os.makedirs("reports", exist_ok=True)

    report = {
        "engine": "D.A.T.E. WLDXAU Candle Window Diagnostic",
        "generated_at_utc": datetime.now(
            timezone.utc
        ).isoformat(),
        "endpoint": WS_URL,
        "symbol": SYMBOL,
        "granularity_seconds": GRANULARITY,
        "authenticated": False,
        "trading_enabled": False,
        "archive_writes_enabled": False,
        "validation_rules_changed": False,
        "windows": [],
        "fatal_error": None
    }

    log("========================================")
    log("D.A.T.E. WLDXAU WINDOW DIAGNOSTIC")
    log("========================================")
    log("Public market data only.")
    log("No archive writes. No trading.")
    log(f"Each historical window will be requested {REPEAT_COUNT} times.")

    client = DerivClient()

    try:
        client.connect()

        server_time_response = client.request({
            "time": 1
        })

        server_epoch = int(server_time_response["time"])

        report["deriv_server_time_epoch"] = server_epoch
        report["deriv_server_time_utc"] = iso_utc(
            server_epoch
        )

        log(
            "Deriv server time: "
            f"{iso_utc(server_epoch)}"
        )

        for window in WINDOWS:
            result = run_window(client, window)
            report["windows"].append(result)

    except Exception as error:
        report["fatal_error"] = {
            "error_type": type(error).__name__,
            "error": str(error)
        }
        log(f"FATAL ERROR: {error}")

    finally:
        client.close()

    report_path = (
        "reports/wldxau_candle_diagnostic.json"
    )

    with open(
        report_path,
        "w",
        encoding="utf-8"
    ) as file:
        json.dump(report, file, indent=2)

    log("========================================")
    log("DIAGNOSTIC SUMMARY")
    log(json.dumps(report, indent=2))
    log("========================================")

    if report["fatal_error"]:
        raise SystemExit(
            "WLDXAU diagnostic did not complete."
        )

    if not any(
        window["successful_request_count"] > 0
        for window in report["windows"]
    ):
        raise SystemExit(
            "No diagnostic window returned usable data."
        )


if __name__ == "__main__":
    main()
