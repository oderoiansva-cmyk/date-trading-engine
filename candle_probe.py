
import json
import math
import os
import time
from datetime import datetime, timezone

import websocket


WS_URL = "wss://api.derivws.com/trading/v1/options/ws/public"

SYMBOL = "1HZ100V"
GRANULARITY = 60
CANDLE_COUNT = 5
REQUEST_TIMEOUT = 30


def log(message):
    print(message, flush=True)


def validate_candles(candles):
    if not isinstance(candles, list) or not candles:
        raise ValueError("Deriv returned no candle records.")

    validated = []
    previous_epoch = None

    for index, candle in enumerate(candles, start=1):
        if not isinstance(candle, dict):
            raise ValueError(f"Candle {index} is not an object.")

        required = ("epoch", "open", "high", "low", "close")

        for field in required:
            if field not in candle:
                raise ValueError(
                    f"Candle {index} is missing {field}."
                )

        epoch = int(candle["epoch"])

        values = {
            field: float(candle[field])
            for field in ("open", "high", "low", "close")
        }

        if epoch <= 0:
            raise ValueError(f"Candle {index} has invalid epoch.")

        if previous_epoch is not None and epoch <= previous_epoch:
            raise ValueError(
                "Candle timestamps are not strictly increasing."
            )

        if not all(
            math.isfinite(value) and value > 0
            for value in values.values()
        ):
            raise ValueError(
                f"Candle {index} contains invalid prices."
            )

        if values["high"] < max(
            values["open"], values["close"], values["low"]
        ):
            raise ValueError(
                f"Candle {index} has an invalid high."
            )

        if values["low"] > min(
            values["open"], values["close"], values["high"]
        ):
            raise ValueError(
                f"Candle {index} has an invalid low."
            )

        validated.append({
            "epoch": epoch,
            **values
        })

        previous_epoch = epoch

    return validated


def main():
    os.makedirs("reports", exist_ok=True)

    report = {
        "engine": "D.A.T.E. Candle History Probe",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "endpoint": WS_URL,
        "symbol": SYMBOL,
        "granularity_seconds": GRANULARITY,
        "requested_candles": CANDLE_COUNT,
        "authenticated": False,
        "trading_enabled": False,
        "status": "started",
        "candles": []
    }

    ws = None

    log("======================================")
    log("D.A.T.E. CANDLE HISTORY PROBE")
    log("======================================")
    log(f"Instrument: {SYMBOL}")
    log(f"Granularity: {GRANULARITY} seconds")
    log(f"Requested candles: {CANDLE_COUNT}")

    try:
        log("Connecting to Deriv public WebSocket...")

        ws = websocket.create_connection(
            WS_URL,
            timeout=REQUEST_TIMEOUT
        )

        log("Connection successful.")

        request_id = 1

        request = {
            "ticks_history": SYMBOL,
            "end": "latest",
            "count": CANDLE_COUNT,
            "style": "candles",
            "granularity": GRANULARITY,
            "req_id": request_id
        }

        log("Requesting candle history...")

        ws.send(json.dumps(request))

        deadline = time.time() + REQUEST_TIMEOUT
        response = None

        while time.time() < deadline:
            incoming = json.loads(ws.recv())

            if incoming.get("req_id") != request_id:
                continue

            if incoming.get("error"):
                raise RuntimeError(
                    incoming["error"].get(
                        "message",
                        "Deriv API returned an error."
                    )
                )

            response = incoming
            break

        if response is None:
            raise TimeoutError(
                "No matching candle response received."
            )

        if response.get("msg_type") != "candles":
            raise ValueError(
                "Unexpected response type: "
                f"{response.get('msg_type')}"
            )

        candles = validate_candles(
            response.get("candles")
        )

        report["candles"] = candles
        report["returned_candles"] = len(candles)
        report["first_candle_epoch"] = candles[0]["epoch"]
        report["last_candle_epoch"] = candles[-1]["epoch"]
        report["response_type"] = response.get("msg_type")
        report["status"] = "success"

        log("--------------------------------------")
        log("CANDLE RESPONSE VALIDATED")
        log("--------------------------------------")

        for candle in candles:
            log(json.dumps(candle))

        log("--------------------------------------")
        log(f"Candles received: {len(candles)}")
        log("Timestamp order: VALID")
        log("OHLC values: VALID")
        log("Trading enabled: False")

    except Exception as error:
        report["status"] = "error"
        report["error"] = str(error)
        log(f"PROBE FAILED: {error}")

    finally:
        if ws:
            ws.close()

        with open(
            "reports/candle_probe_latest.json",
            "w",
            encoding="utf-8"
        ) as file:
            json.dump(report, file, indent=2)

        log("Probe report saved.")

    if report["status"] != "success":
        raise SystemExit(1)

    log("CANDLE HISTORY PROBE COMPLETED SUCCESSFULLY.")


if __name__ == "__main__":
    main()
