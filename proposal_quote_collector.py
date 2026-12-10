import csv
import json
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

CURRENCY = "USD"
STAKE_AMOUNT = 1
DURATIONS_TICKS = [5, 10]
CONTRACT_TYPES = ["CALL", "PUT"]

REQUEST_TIMEOUT = 25
PROPOSAL_PAUSE_SECONDS = 1.1


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def log(message):
    print(message, flush=True)


class DerivPublicClient:
    def __init__(self):
        self.ws = None
        self.req_id = 0

    def connect(self):
        self.ws = websocket.create_connection(
            WS_URL,
            timeout=REQUEST_TIMEOUT,
        )

    def close(self):
        if self.ws:
            self.ws.close()
            self.ws = None

    def request(self, payload):
        if not self.ws:
            raise RuntimeError("WebSocket is not connected.")

        self.req_id += 1
        request_id = self.req_id

        request = dict(payload)
        request["req_id"] = request_id

        self.ws.send(json.dumps(request))
        deadline = time.time() + REQUEST_TIMEOUT

        while time.time() < deadline:
            try:
                raw = self.ws.recv()
                response = json.loads(raw)
            except websocket.WebSocketTimeoutException:
                continue

            if response.get("req_id") != request_id:
                continue

            if response.get("error"):
                error = response["error"]
                raise RuntimeError(
                    error.get("message", "Deriv API error")
                )

            return response

        raise TimeoutError(
            f"Request {request_id} timed out."
        )


def extract_available_types(response):
    available = (
        response.get("contracts_for", {}).get("available", [])
    )

    found = set()

    for item in available:
        contract_type = item.get("contract_type")

        if contract_type:
            found.add(str(contract_type).upper())

    return available, found


def proposal_payload(symbol, contract_type, duration):
    return {
        "proposal": 1,
        "amount": STAKE_AMOUNT,
        "basis": "stake",
        "contract_type": contract_type,
        "currency": CURRENCY,
        "duration": duration,
        "duration_unit": "t",
        "underlying_symbol": symbol,
    }


def quote_record(
    symbol,
    contract_type,
    duration,
    request_payload,
):
    return {
        "symbol": symbol,
        "contract_type": contract_type,
        "duration": duration,
        "duration_unit": "t",
        "currency": CURRENCY,
        "stake_amount": STAKE_AMOUNT,
        "basis": "stake",
        "requested_at_utc": utc_now(),
        "status": "started",
        "request": request_payload,
        "proposal_id": None,
        "ask_price": None,
        "payout": None,
        "spot": None,
        "spot_time": None,
        "date_start": None,
        "date_expiry": None,
        "longcode": None,
        "error": None,
        "response": None,
    }


def collect_proposal(
    client,
    symbol,
    contract_type,
    duration,
):
    payload = proposal_payload(
        symbol,
        contract_type,
        duration,
    )

    record = quote_record(
        symbol,
        contract_type,
        duration,
        payload,
    )

    try:
        response = client.request(payload)
        proposal = response.get("proposal")

        if not proposal:
            raise RuntimeError(
                "API response did not contain a proposal object."
            )

        record.update({
            "status": "SUCCESS",
            "proposal_id": proposal.get("id"),
            "ask_price": proposal.get("ask_price"),
            "payout": proposal.get("payout"),
            "spot": proposal.get("spot"),
            "spot_time": proposal.get("spot_time"),
            "date_start": proposal.get("date_start"),
            "date_expiry": proposal.get("date_expiry"),
            "longcode": proposal.get("longcode"),
            "response": response,
        })

    except Exception as error:
        record["status"] = "ERROR"
        record["error"] = (
            f"{type(error).__name__}: {error}"
        )

    return record


def main():
    os.makedirs("reports/proposal_quotes", exist_ok=True)

    generated_at = datetime.now(timezone.utc)
    timestamp = generated_at.strftime("%Y%m%dT%H%M%SZ")

    output = {
        "engine": "D.A.T.E. Proposal Quote Collector",
        "generated_at_utc": generated_at.isoformat(),
        "endpoint": WS_URL,
        "currency": CURRENCY,
        "stake_amount": STAKE_AMOUNT,
        "basis": "stake",
        "durations_ticks": DURATIONS_TICKS,
        "contract_types_requested": CONTRACT_TYPES,
        "symbols_requested": SYMBOLS,
        "authenticated": False,
        "trading_enabled": False,
        "execution_enabled": False,
        "buy_calls": 0,
        "sell_calls": 0,
        "account_authorization_used": False,
        "proposal_requests_are_quotes_only": True,
        "symbol_metadata": [],
        "quotes": [],
        "errors": [],
    }

    client = DerivPublicClient()

    try:
        client.connect()
        log("Connected to Deriv public WebSocket.")

        time_response = client.request({"time": 1})
        output["deriv_server_time"] = time_response.get("time")

        for index, symbol in enumerate(SYMBOLS, start=1):
            log(
                f"[{index}/{len(SYMBOLS)}] "
                f"Checking contracts for {symbol}"
            )

            metadata = {
                "symbol": symbol,
                "status": "started",
                "available_contract_types": [],
                "call_available": False,
                "put_available": False,
                "error": None,
            }

            output["symbol_metadata"].append(metadata)

            try:
                response = client.request({
                    "contracts_for": symbol
                })

                available, available_types = (
                    extract_available_types(response)
                )

                metadata["available_contract_types"] = sorted(
                    available_types
                )
                metadata["call_available"] = (
                    "CALL" in available_types
                )
                metadata["put_available"] = (
                    "PUT" in available_types
                )
                metadata["status"] = "SUCCESS"

                # Preserve the metadata returned by Deriv.
                metadata["available_contract_details"] = available

                for contract_type in CONTRACT_TYPES:
                    if contract_type not in available_types:
                        output["errors"].append({
                            "symbol": symbol,
                            "contract_type": contract_type,
                            "error_type": "UnsupportedContract",
                            "error": (
                                "Contract type not listed by "
                                "contracts_for."
                            ),
                            "recorded_at_utc": utc_now(),
                        })
                        continue

                    for duration in DURATIONS_TICKS:
                        record = collect_proposal(
                            client,
                            symbol,
                            contract_type,
                            duration,
                        )

                        output["quotes"].append(record)

                        log(
                            f"  {contract_type} "
                            f"{duration} ticks: "
                            f"{record['status']}"
                        )

                        time.sleep(PROPOSAL_PAUSE_SECONDS)

            except Exception as error:
                metadata["status"] = "ERROR"
                metadata["error"] = (
                    f"{type(error).__name__}: {error}"
                )

                output["errors"].append({
                    "symbol": symbol,
                    "error_type": type(error).__name__,
                    "error": str(error),
                    "recorded_at_utc": utc_now(),
                })

        output["connection_status"] = "COMPLETED"

    except Exception as error:
        output["connection_status"] = "FAILED"
        output["fatal_error"] = (
            f"{type(error).__name__}: {error}"
        )

    finally:
        client.close()

    successful_quotes = [
        item for item in output["quotes"]
        if item["status"] == "SUCCESS"
    ]

    failed_quotes = [
        item for item in output["quotes"]
        if item["status"] == "ERROR"
    ]

    output["summary"] = {
        "symbols_requested": len(SYMBOLS),
        "symbols_metadata_successful": sum(
            item["status"] == "SUCCESS"
            for item in output["symbol_metadata"]
        ),
        "proposal_quotes_requested": len(output["quotes"]),
        "successful_quotes": len(successful_quotes),
        "failed_quotes": len(failed_quotes),
        "unsupported_contract_errors": sum(
            item.get("error_type") == "UnsupportedContract"
            for item in output["errors"]
        ),
        "total_errors": len(output["errors"]),
        "authenticated": False,
        "trading_enabled": False,
        "execution_enabled": False,
        "buy_calls": 0,
        "sell_calls": 0,
    }

    json_path = (
        f"reports/proposal_quotes/"
        f"proposal_quotes_{timestamp}.json"
    )

    latest_json_path = (
        "reports/proposal_quotes/"
        "proposal_quotes_latest.json"
    )

    with open(json_path, "w", encoding="utf-8") as file:
        json.dump(
            output,
            file,
            indent=2,
            allow_nan=False,
        )

    with open(
        latest_json_path,
        "w",
        encoding="utf-8",
    ) as file:
        json.dump(
            output,
            file,
            indent=2,
            allow_nan=False,
        )

    csv_fields = [
        "symbol",
        "contract_type",
        "duration",
        "duration_unit",
        "currency",
        "stake_amount",
        "status",
        "proposal_id",
        "ask_price",
        "payout",
        "spot",
        "spot_time",
        "date_start",
        "date_expiry",
        "longcode",
        "requested_at_utc",
        "error",
    ]

    csv_path = (
        f"reports/proposal_quotes/"
        f"proposal_quotes_{timestamp}.csv"
    )

    latest_csv_path = (
        "reports/proposal_quotes/"
        "proposal_quotes_latest.csv"
    )

    for path in (csv_path, latest_csv_path):
        with open(
            path,
            "w",
            newline="",
            encoding="utf-8",
        ) as file:
            writer = csv.DictWriter(
                file,
                fieldnames=csv_fields,
                extrasaction="ignore",
            )
            writer.writeheader()
            writer.writerows(output["quotes"])

    log("======================================")
    log("PROPOSAL QUOTE COLLECTION FINISHED")
    log(json.dumps(output["summary"], indent=2))

    if output.get("fatal_error"):
        raise SystemExit(1)

    if not successful_quotes:
        raise SystemExit(
            "No successful proposal quotes were collected."
        )


if __name__ == "__main__":
    main()
