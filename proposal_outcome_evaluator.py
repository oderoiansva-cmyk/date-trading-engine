
#!/usr/bin/env python3
"""
D.A.T.E. Phase 5C — Proposal Proxy Research Evaluator.

Reads archived proposal quotes and historical ticks.
Treats proposal spot as a research reference, NOT an executed entry.
Checks the tick sequence for gaps before calculating proxy outcomes.

No Deriv requests, authentication, account access, buy/sell calls,
or trading execution. No hypothetical P/L is calculated.
"""

import csv
import gzip
import json
import math
import os
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

QUOTE_ROOT = Path(
    os.getenv("DATE_PROPOSAL_QUOTE_ROOT", "../archive/proposal_quotes")
)
TICK_ROOT = Path(
    os.getenv("DATE_TICK_ARCHIVE_ROOT", "../archive/tick_data")
)
REPORT_ROOT = Path("reports/proposal_outcomes")

EXPECTED_SYMBOLS = {
    "1HZ25V", "1HZ50V", "1HZ75V", "1HZ90V",
    "BOOM300N", "JD100", "JD75",
    "RDBEAR", "R_25", "R_50",
}

NOMINAL_INTERVAL = {
    "1HZ25V": 1,
    "1HZ50V": 1,
    "1HZ75V": 1,
    "1HZ90V": 1,
    "BOOM300N": 1,
    "JD100": 1,
    "JD75": 1,
    "RDBEAR": 2,
    "R_25": 2,
    "R_50": 2,
}

PRICE_TOLERANCE = 1e-8


def log(message):
    print(message, flush=True)


def safe_number(value):
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError, OverflowError):
        return None


def safe_epoch(value):
    try:
        number = int(value)
        if number > 0 and str(number) == str(value).strip():
            return number
    except (TypeError, ValueError, OverflowError):
        pass
    return None


def utc_iso(epoch):
    if epoch is None:
        return None
    return datetime.fromtimestamp(
        int(epoch), timezone.utc
    ).isoformat()


def load_quotes():
    files = sorted(QUOTE_ROOT.rglob("proposal_quotes_*.json"))

    if not files:
        raise FileNotFoundError(
            f"No timestamped quote files found in {QUOTE_ROOT}"
        )

    quotes = []
    seen = set()
    malformed = 0
    source_files_read = 0

    for path in files:
        try:
            with path.open("r", encoding="utf-8") as handle:
                document = json.load(handle)
        except (OSError, json.JSONDecodeError) as exc:
            log(f"WARNING: Cannot read {path}: {exc}")
            continue

        if not isinstance(document, dict):
            continue

        source_files_read += 1
        records = document.get("quotes", [])

        if not isinstance(records, list):
            continue

        for record in records:
            if not isinstance(record, dict):
                malformed += 1
                continue

            if record.get("status") != "SUCCESS":
                continue

            symbol = str(record.get("symbol", "")).strip()
            contract_type = str(
                record.get("contract_type", "")
            ).upper()
            duration = safe_number(record.get("duration"))
            duration_unit = str(
                record.get("duration_unit", "")
            ).lower()
            spot_time = safe_epoch(record.get("spot_time"))
            expiry = safe_epoch(record.get("date_expiry"))
            spot = safe_number(record.get("spot"))

            if (
                symbol not in EXPECTED_SYMBOLS
                or contract_type not in {"CALL", "PUT"}
                or duration is None
                or duration <= 0
                or not duration.is_integer()
                or duration_unit != "t"
                or spot_time is None
                or expiry is None
                or spot is None
                or spot <= 0
            ):
                malformed += 1
                continue

            key = (
                path.name, symbol, contract_type,
                int(duration), spot_time, spot
            )

            if key in seen:
                continue
            seen.add(key)

            quotes.append({
                "source_file": path.name,
                "symbol": symbol,
                "contract_type": contract_type,
                "duration": int(duration),
                "duration_unit": duration_unit,
                "currency": record.get("currency"),
                "stake_amount": safe_number(
                    record.get("stake_amount")
                ),
                "ask_price": safe_number(
                    record.get("ask_price")
                ),
                "payout": safe_number(record.get("payout")),
                "proposal_spot": spot,
                "proposal_spot_time": spot_time,
                "date_expiry": expiry,
                "longcode": record.get("longcode"),
            })

    if not quotes:
        raise ValueError("No valid successful proposal quotes found.")

    return quotes, {
        "source_files_found": len(files),
        "source_files_read": source_files_read,
        "successful_quotes_loaded": len(quotes),
        "malformed_quotes_skipped": malformed,
    }


def load_tick_events():
    files = sorted(TICK_ROOT.rglob("ticks_*.csv.gz"))

    if not files:
        raise FileNotFoundError(
            f"No compressed tick batches found in {TICK_ROOT}"
        )

    events = defaultdict(lambda: defaultdict(set))

    stats = {
        "batch_files_found": len(files),
        "batch_files_read": 0,
        "valid_tick_rows": 0,
        "invalid_tick_rows": 0,
        "unknown_symbol_rows": 0,
        "exact_duplicate_rows": 0,
        "ambiguous_timestamp_groups": 0,
    }

    for path in files:
        try:
            with gzip.open(
                path, "rt", encoding="utf-8", newline=""
            ) as handle:
                reader = csv.DictReader(handle)
                required = {"symbol", "epoch", "price"}

                if (
                    not reader.fieldnames
                    or not required.issubset(set(reader.fieldnames))
                ):
                    log(f"WARNING: Invalid CSV header: {path}")
                    continue

                stats["batch_files_read"] += 1

                for row in reader:
                    symbol = str(row.get("symbol", "")).strip()

                    if symbol not in EXPECTED_SYMBOLS:
                        stats["unknown_symbol_rows"] += 1
                        continue

                    epoch = safe_epoch(row.get("epoch"))
                    price = safe_number(row.get("price"))

                    if epoch is None or price is None or price <= 0:
                        stats["invalid_tick_rows"] += 1
                        continue

                    stats["valid_tick_rows"] += 1
                    price_set = events[symbol][epoch]

                    if price in price_set:
                        stats["exact_duplicate_rows"] += 1

                    price_set.add(price)

        except (OSError, EOFError, gzip.BadGzipFile) as exc:
            log(f"WARNING: Cannot read {path}: {exc}")

    timelines = {}

    for symbol, timestamp_map in events.items():
        timeline = []

        for epoch in sorted(timestamp_map):
            prices = timestamp_map[epoch]

            if len(prices) > 1:
                stats["ambiguous_timestamp_groups"] += 1
                timeline.append({
                    "epoch": epoch,
                    "price": None,
                    "ambiguous": True,
                })
            else:
                timeline.append({
                    "epoch": epoch,
                    "price": next(iter(prices)),
                    "ambiguous": False,
                })

        timelines[symbol] = timeline

    return timelines, stats


def find_exact_index(timeline, epoch):
    for index, event in enumerate(timeline):
        if event["epoch"] == epoch:
            return index
        if event["epoch"] > epoch:
            break
    return None


def classify_quote(quote, timelines):
    symbol = quote["symbol"]
    timeline = timelines.get(symbol, [])

    result = {
        **quote,
        "proposal_spot_utc": utc_iso(
            quote["proposal_spot_time"]
        ),
        "date_expiry_utc": utc_iso(quote["date_expiry"]),
        "proposal_spot_archive_status": "NOT_FOUND",
        "archived_reference_price": None,
        "proxy_settlement_epoch": None,
        "proxy_settlement_utc": None,
        "proxy_settlement_price": None,
        "proxy_tick_number": None,
        "proxy_expiry_offset_seconds": None,
        "proxy_direction": None,
        "proxy_directional_result": None,
        "proxy_status": None,
        "sequence_gap_count": None,
        "largest_sequence_interval_seconds": None,
        "outcome_type": "PROPOSAL_BASED_PROXY_ONLY",
    }

    entry_index = find_exact_index(
        timeline, quote["proposal_spot_time"]
    )

    if entry_index is None:
        result["proxy_status"] = "REFERENCE_TICK_NOT_FOUND"
        return result

    entry_event = timeline[entry_index]

    if entry_event["ambiguous"]:
        result["proposal_spot_archive_status"] = "AMBIGUOUS"
        result["proxy_status"] = "AMBIGUOUS_REFERENCE_TICK"
        return result

    archived_price = entry_event["price"]
    result["archived_reference_price"] = archived_price

    if not math.isclose(
        archived_price,
        quote["proposal_spot"],
        rel_tol=0,
        abs_tol=PRICE_TOLERANCE,
    ):
        result["proposal_spot_archive_status"] = "PRICE_DIFFERENCE"
        result["proxy_status"] = "REFERENCE_PRICE_MISMATCH"
        return result

    result["proposal_spot_archive_status"] = (
        "PROPOSAL_SPOT_MATCHES_ARCHIVE"
    )

    duration = quote["duration"]
    target_index = entry_index + duration

    if target_index >= len(timeline):
        result["proxy_status"] = "INSUFFICIENT_FUTURE_TICKS"
        return result

    sequence = timeline[entry_index + 1:target_index + 1]

    if len(sequence) != duration:
        result["proxy_status"] = "INSUFFICIENT_FUTURE_TICKS"
        return result

    if any(event["ambiguous"] for event in sequence):
        result["proxy_status"] = "AMBIGUOUS_TICK_SEQUENCE"
        return result

    all_events = [entry_event] + sequence
    intervals = [
        all_events[i]["epoch"] - all_events[i - 1]["epoch"]
        for i in range(1, len(all_events))
    ]

    nominal = NOMINAL_INTERVAL[symbol]
    gap_count = sum(interval > nominal for interval in intervals)

    result["sequence_gap_count"] = gap_count
    result["largest_sequence_interval_seconds"] = (
        max(intervals) if intervals else None
    )

    if gap_count:
        result["proxy_status"] = "GAP_IN_PROXY_SEQUENCE"
        return result

    settlement = sequence[-1]
    settlement_price = settlement["price"]
    change = settlement_price - quote["proposal_spot"]

    result["proxy_tick_number"] = duration
    result["proxy_settlement_epoch"] = settlement["epoch"]
    result["proxy_settlement_utc"] = utc_iso(
        settlement["epoch"]
    )
    result["proxy_settlement_price"] = settlement_price
    result["proxy_expiry_offset_seconds"] = (
        settlement["epoch"] - quote["date_expiry"]
    )

    if change > 0:
        result["proxy_direction"] = "UP"
    elif change < 0:
        result["proxy_direction"] = "DOWN"
    else:
        result["proxy_direction"] = "NO_CHANGE"

    longcode = str(quote.get("longcode") or "").lower()

    if "strictly higher" in longcode:
        result["proxy_directional_result"] = (
            "PROXY_WIN" if settlement_price > quote["proposal_spot"]
            else "PROXY_LOSS"
        )
    elif "strictly lower" in longcode:
        result["proxy_directional_result"] = (
            "PROXY_WIN" if settlement_price < quote["proposal_spot"]
            else "PROXY_LOSS"
        )
    else:
        result["proxy_status"] = "CONTRACT_RULE_NOT_RECOGNIZED"
        return result

    result["proxy_status"] = "PROXY_SEQUENCE_COMPLETE"
    return result


def main():
    log("Loading archived proposal quotes...")
    quotes, quote_stats = load_quotes()
    log(f"Loaded {len(quotes)} successful quotes.")

    log("Loading archived tick events...")
    timelines, tick_stats = load_tick_events()

    results = [
        classify_quote(quote, timelines)
        for quote in quotes
    ]

    complete = [
        row for row in results
        if row["proxy_status"] == "PROXY_SEQUENCE_COMPLETE"
    ]

    wins = sum(
        row["proxy_directional_result"] == "PROXY_WIN"
        for row in complete
    )
    losses = sum(
        row["proxy_directional_result"] == "PROXY_LOSS"
        for row in complete
    )

    by_status = defaultdict(int)
    by_symbol = defaultdict(list)

    for row in results:
        by_status[row["proxy_status"]] += 1
        by_symbol[row["symbol"]].append(row)

    summary = {
        "generated_at_utc": datetime.now(
            timezone.utc
        ).isoformat(),
        "phase": "5C — Proposal Proxy Research",
        "quotes_loaded": len(results),
        "proxy_sequences_complete": len(complete),
        "proxy_wins": wins,
        "proxy_losses": losses,
        "proxy_win_rate_percent": (
            round(100 * wins / len(complete), 4)
            if complete else None
        ),
        "status_counts": dict(sorted(by_status.items())),
        "quote_source_metadata": quote_stats,
        "tick_archive_scan": tick_stats,
        "per_symbol": {},
        "entry_is_verified_contract_entry": False,
        "outcomes_are_verified_contract_outcomes": False,
        "hypothetical_pnl_calculated": False,
        "authenticated": False,
        "new_deriv_requests": 0,
        "buy_calls": 0,
        "sell_calls": 0,
        "trading_enabled": False,
        "execution_enabled": False,
        "read_only": True,
        "methodology": (
            "The proposal spot and spot_time are used only as a "
            "historical reference anchor. The evaluator checks the "
            "next N archived timestamp events as a proxy sequence, "
            "where N is the requested tick duration. It rejects "
            "sequences containing intervals longer than the nominal "
            "symbol cadence. This is not an executed-contract "
            "reconstruction."
        ),
        "important_note": (
            "Deriv defines a Digital Options entry spot as the next "
            "tick after its servers process the contract. A proposal "
            "quote does not establish that processing event. Results "
            "are research proxies only; no executed entry, settlement, "
            "or realized profit is established."
        ),
    }

    for symbol, rows in sorted(by_symbol.items()):
        symbol_complete = [
            row for row in rows
            if row["proxy_status"] == "PROXY_SEQUENCE_COMPLETE"
        ]
        symbol_wins = sum(
            row["proxy_directional_result"] == "PROXY_WIN"
            for row in symbol_complete
        )

        summary["per_symbol"][symbol] = {
            "quotes": len(rows),
            "complete_proxy_sequences": len(symbol_complete),
            "proxy_wins": symbol_wins,
            "proxy_losses": (
                len(symbol_complete) - symbol_wins
            ),
            "sequence_gap_cases": sum(
                row["proxy_status"] == "GAP_IN_PROXY_SEQUENCE"
                for row in rows
            ),
        }

    REPORT_ROOT.mkdir(parents=True, exist_ok=True)

    json_path = REPORT_ROOT / "proposal_proxy_latest.json"
    csv_path = REPORT_ROOT / "proposal_proxy_latest.csv"

    with json_path.open("w", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=2, allow_nan=False)

    fields = [
        "source_file", "symbol", "contract_type", "duration",
        "proposal_spot", "proposal_spot_time",
        "proposal_spot_archive_status",
        "proxy_settlement_epoch", "proxy_settlement_price",
        "proxy_tick_number", "proxy_expiry_offset_seconds",
        "proxy_direction", "proxy_directional_result",
        "proxy_status", "sequence_gap_count",
        "largest_sequence_interval_seconds", "outcome_type",
    ]

    with csv_path.open(
        "w", encoding="utf-8", newline=""
    ) as handle:
        writer = csv.DictWriter(
            handle, fieldnames=fields, extrasaction="ignore"
        )
        writer.writeheader()
        writer.writerows(results)

    log("========================================")
    log("D.A.T.E. PHASE 5C — PROXY RESEARCH RESULTS")
    log(json.dumps(summary, indent=2))
    log("Reports saved to reports/proposal_outcomes/")

    if not complete:
        raise SystemExit(
            "No complete proxy sequences. Review archive coverage."
        )


if __name__ == "__main__":
    main()
