
#!/usr/bin/env python3
"""
D.A.T.E. Phase 5B — Tick-count outcome evaluator.

Read-only historical reconstruction of Deriv tick-duration proposals.

No Deriv requests, authentication, account access, buy/sell calls,
or trading execution.
"""

from __future__ import annotations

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
    if not QUOTE_ROOT.exists():
        raise FileNotFoundError(
            f"Quote archive not found: {QUOTE_ROOT}"
        )

    files = sorted(
        QUOTE_ROOT.rglob("proposal_quotes_*.json")
    )

    if not files:
        raise FileNotFoundError(
            "No timestamped proposal quote JSON files found."
        )

    quotes = []
    seen = set()
    duplicate_count = 0
    malformed_count = 0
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
                malformed_count += 1
                continue

            if record.get("status") != "SUCCESS":
                continue

            symbol = str(record.get("symbol", "")).strip()
            contract_type = str(
                record.get("contract_type", "")
            ).upper()

            entry_epoch = safe_epoch(record.get("spot_time"))
            expiry_epoch = safe_epoch(record.get("date_expiry"))
            entry_spot = safe_number(record.get("spot"))
            duration = safe_number(record.get("duration"))

            duration_unit = str(
                record.get("duration_unit", "")
            ).lower()

            if (
                symbol not in EXPECTED_SYMBOLS
                or contract_type not in {"CALL", "PUT"}
                or entry_epoch is None
                or expiry_epoch is None
                or entry_spot is None
                or entry_spot <= 0
                or duration is None
                or duration <= 0
                or not duration.is_integer()
            ):
                malformed_count += 1
                continue

            proposal_id = record.get("proposal_id")

            unique_key = (
                str(proposal_id)
                if proposal_id
                else (
                    f"{path.name}|{symbol}|{contract_type}|"
                    f"{duration}|{entry_epoch}|{entry_spot}"
                )
            )

            if unique_key in seen:
                duplicate_count += 1
                continue

            seen.add(unique_key)

            quotes.append({
                "proposal_id": proposal_id,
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
                "entry_spot": entry_spot,
                "entry_epoch": entry_epoch,
                "expiry_epoch": expiry_epoch,
                "longcode": record.get("longcode"),
            })

    if not quotes:
        raise ValueError("No valid successful quotes found.")

    metadata = {
        "source_files_found": len(files),
        "source_files_read": source_files_read,
        "successful_quotes_loaded": len(quotes),
        "duplicate_quotes_skipped": duplicate_count,
        "malformed_quotes_skipped": malformed_count,
    }

    return quotes, metadata


def load_tick_events():
    """
    Store one price per symbol and epoch.

    Exact duplicate rows across overlapping batches are deduplicated.
    Multiple different prices at one timestamp are retained as an
    ambiguous timestamp; their ordering cannot safely be reconstructed.
    """

    if not TICK_ROOT.exists():
        raise FileNotFoundError(
            f"Tick archive not found: {TICK_ROOT}"
        )

    files = sorted(TICK_ROOT.rglob("ticks_*.csv.gz"))

    if not files:
        raise FileNotFoundError("No compressed tick batches found.")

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

                    if (
                        epoch is None
                        or price is None
                        or price <= 0
                    ):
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
        timelines[symbol] = []

        for epoch in sorted(timestamp_map):
            prices = timestamp_map[epoch]

            if len(prices) > 1:
                stats["ambiguous_timestamp_groups"] += 1
                timelines[symbol].append({
                    "epoch": epoch,
                    "price": None,
                    "ambiguous": True,
                })
            else:
                timelines[symbol].append({
                    "epoch": epoch,
                    "price": next(iter(prices)),
                    "ambiguous": False,
                })

    return timelines, stats


def find_entry_index(timeline, entry_epoch):
    for index, event in enumerate(timeline):
        if event["epoch"] == entry_epoch:
            return index
        if event["epoch"] > entry_epoch:
            break
    return None


def classify_quote(quote, timelines):
    symbol = quote["symbol"]
    timeline = timelines.get(symbol, [])

    result = {
        **quote,
        "entry_utc": utc_iso(quote["entry_epoch"]),
        "date_expiry_utc": utc_iso(quote["expiry_epoch"]),
        "entry_tick_price": None,
        "entry_tick_status": "NOT_FOUND",
        "settlement_tick_epoch": None,
        "settlement_tick_utc": None,
        "settlement_tick_price": None,
        "settlement_tick_number": None,
        "settlement_time_offset_seconds": None,
        "date_expiry_epoch_tick_status": None,
        "price_change": None,
        "price_change_percent": None,
        "directional_outcome": None,
        "settlement_outcome": None,
        "settlement_status": None,
        "settlement_rule_source": None,
        "gross_payout_if_won": None,
        "net_result_if_won": None,
        "net_result_if_lost": None,
    }

    if quote["duration_unit"] != "t":
        result["settlement_status"] = "UNSUPPORTED_DURATION_UNIT"
        return result

    entry_index = find_entry_index(
        timeline, quote["entry_epoch"]
    )

    if entry_index is None:
        result["entry_tick_status"] = "NO_EXACT_ENTRY_TIMESTAMP"
        result["settlement_status"] = "ENTRY_NOT_VERIFIED"
        return result

    entry_event = timeline[entry_index]

    if entry_event["ambiguous"]:
        result["entry_tick_status"] = "AMBIGUOUS_ENTRY_TIMESTAMP"
        result["settlement_status"] = "ENTRY_NOT_VERIFIED"
        return result

    archived_entry_price = entry_event["price"]
    result["entry_tick_price"] = archived_entry_price

    if not math.isclose(
        archived_entry_price,
        quote["entry_spot"],
        rel_tol=0,
        abs_tol=PRICE_TOLERANCE,
    ):
        result["entry_tick_status"] = "ENTRY_PRICE_DIFFERENCE"
        result["settlement_status"] = "ENTRY_NOT_VERIFIED"
        return result

    result["entry_tick_status"] = "MATCH"

    duration = quote["duration"]
    target_index = entry_index + duration

    if target_index >= len(timeline):
        result["settlement_status"] = "PENDING_TICK_COVERAGE"
        return result

    # Every subsequent event up to the target must be unambiguous.
    required_events = timeline[entry_index + 1:target_index + 1]

    if len(required_events) != duration:
        result["settlement_status"] = "PENDING_TICK_COVERAGE"
        return result

    if any(event["ambiguous"] for event in required_events):
        result["settlement_status"] = "AMBIGUOUS_TICK_SEQUENCE"
        return result

    settlement_event = timeline[target_index]
    settlement_epoch = settlement_event["epoch"]
    settlement_price = settlement_event["price"]

    result["settlement_tick_number"] = duration
    result["settlement_tick_epoch"] = settlement_epoch
    result["settlement_tick_utc"] = utc_iso(settlement_epoch)
    result["settlement_tick_price"] = settlement_price
    result["settlement_time_offset_seconds"] = (
        settlement_epoch - quote["expiry_epoch"]
    )

    result["date_expiry_epoch_tick_status"] = (
        "MATCH"
        if settlement_epoch == quote["expiry_epoch"]
        else "TIME_OFFSET"
    )

    change = settlement_price - quote["entry_spot"]
    result["price_change"] = change
    result["price_change_percent"] = (
        change / quote["entry_spot"] * 100
    )

    longcode = str(quote.get("longcode") or "").lower()

    if "strictly higher" in longcode:
        rule = "STRICTLY_HIGHER"
        won = settlement_price > quote["entry_spot"]
    elif "strictly lower" in longcode:
        rule = "STRICTLY_LOWER"
        won = settlement_price < quote["entry_spot"]
    else:
        rule = None
        won = None

    result["settlement_rule_source"] = (
        "PROPOSAL_LONGCODE" if rule else "NOT_CONFIRMED"
    )

    if settlement_price == quote["entry_spot"]:
        result["directional_outcome"] = "NO_CHANGE"
    elif settlement_price > quote["entry_spot"]:
        result["directional_outcome"] = "UP"
    else:
        result["directional_outcome"] = "DOWN"

    if won is None:
        result["settlement_status"] = "RULE_NOT_CONFIRMED"
        return result

    result["settlement_status"] = "SETTLED_BY_TICK_COUNT"
    result["settlement_outcome"] = "WIN" if won else "LOSS"

    ask = quote["ask_price"]
    payout = quote["payout"]

    if ask is not None and payout is not None:
        result["gross_payout_if_won"] = payout
        result["net_result_if_won"] = payout - ask
        result["net_result_if_lost"] = -ask

    return result


def summarize(results, quote_metadata, tick_stats):
    counts = defaultdict(int)
    by_symbol = defaultdict(list)

    for item in results:
        counts[item["settlement_status"]] += 1
        by_symbol[item["symbol"]].append(item)

    settled = [
        item for item in results
        if item["settlement_status"] == "SETTLED_BY_TICK_COUNT"
    ]

    wins = sum(
        item["settlement_outcome"] == "WIN"
        for item in settled
    )
    losses = sum(
        item["settlement_outcome"] == "LOSS"
        for item in settled
    )

    pnl_rows = [
        item for item in settled
        if item["net_result_if_won"] is not None
    ]

    hypothetical_net = sum(
        item["net_result_if_won"]
        if item["settlement_outcome"] == "WIN"
        else item["net_result_if_lost"]
        for item in pnl_rows
    )

    symbol_summary = {}

    for symbol, items in sorted(by_symbol.items()):
        symbol_settled = [
            item for item in items
            if item["settlement_status"] == "SETTLED_BY_TICK_COUNT"
        ]

        symbol_wins = sum(
            item["settlement_outcome"] == "WIN"
            for item in symbol_settled
        )

        symbol_summary[symbol] = {
            "quotes": len(items),
            "settled_by_tick_count": len(symbol_settled),
            "wins": symbol_wins,
            "losses": len(symbol_settled) - symbol_wins,
            "date_expiry_epoch_matches": sum(
                item["date_expiry_epoch_tick_status"] == "MATCH"
                for item in symbol_settled
            ),
            "date_expiry_epoch_offsets": sum(
                item["date_expiry_epoch_tick_status"] == "TIME_OFFSET"
                for item in symbol_settled
            ),
        }

    return {
        "generated_at_utc": datetime.now(
            timezone.utc
        ).isoformat(),
        "engine": "D.A.T.E. Proposal Outcome Evaluator",
        "phase": "5B — Tick-count alignment",
        "quotes_loaded": len(results),
        "settled_by_tick_count": len(settled),
        "pending_tick_coverage": counts["PENDING_TICK_COVERAGE"],
        "entry_not_verified": counts["ENTRY_NOT_VERIFIED"],
        "ambiguous_tick_sequences": counts["AMBIGUOUS_TICK_SEQUENCE"],
        "unsupported_duration_units": counts["UNSUPPORTED_DURATION_UNIT"],
        "settlement_rules_not_confirmed": counts["RULE_NOT_CONFIRMED"],
        "directional_wins": wins,
        "directional_losses": losses,
        "directional_win_rate_percent": (
            round(100 * wins / len(settled), 4)
            if settled else None
        ),
        "quotes_with_hypothetical_pnl": len(pnl_rows),
        "hypothetical_net_on_matched_quotes": (
            round(hypothetical_net, 8)
            if pnl_rows else None
        ),
        "entry_tick_matches": sum(
            item["entry_tick_status"] == "MATCH"
            for item in results
        ),
        "quote_source_metadata": quote_metadata,
        "tick_archive_scan": tick_stats,
        "per_symbol": symbol_summary,
        "authenticated": False,
        "new_deriv_requests": 0,
        "buy_calls": 0,
        "sell_calls": 0,
        "trading_enabled": False,
        "execution_enabled": False,
        "read_only": True,
        "methodology": (
            "Tick-duration contracts are reconstructed by counting "
            "the specified number of subsequent archived ticks after "
            "the exact entry spot_time. date_expiry is retained as a "
            "separate timestamp cross-check. Ambiguous or unavailable "
            "ticks are not substituted or interpolated."
        ),
        "important_note": (
            "Historical reconstruction only. This is not a record of "
            "executed contracts and does not establish profitability, "
            "future performance, or executable prices."
        ),
    }


def write_reports(results, summary):
    REPORT_ROOT.mkdir(parents=True, exist_ok=True)

    json_path = REPORT_ROOT / "proposal_outcomes_latest.json"
    csv_path = REPORT_ROOT / "proposal_outcomes_latest.csv"

    with json_path.open("w", encoding="utf-8") as handle:
        json.dump(
            {"summary": summary, "results": results},
            handle,
            indent=2,
            allow_nan=False,
        )

    fields = [
        "proposal_id",
        "source_file",
        "symbol",
        "contract_type",
        "duration",
        "duration_unit",
        "currency",
        "stake_amount",
        "ask_price",
        "payout",
        "entry_spot",
        "entry_epoch",
        "entry_utc",
        "entry_tick_price",
        "entry_tick_status",
        "expiry_epoch",
        "date_expiry_utc",
        "settlement_tick_number",
        "settlement_tick_epoch",
        "settlement_tick_utc",
        "settlement_tick_price",
        "settlement_time_offset_seconds",
        "date_expiry_epoch_tick_status",
        "settlement_status",
        "price_change",
        "price_change_percent",
        "directional_outcome",
        "settlement_outcome",
        "settlement_rule_source",
        "gross_payout_if_won",
        "net_result_if_won",
        "net_result_if_lost",
        "longcode",
    ]

    with csv_path.open(
        "w", newline="", encoding="utf-8"
    ) as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=fields,
            extrasaction="ignore",
        )
        writer.writeheader()
        writer.writerows(results)

    log("========================================")
    log("D.A.T.E. PHASE 5B — TICK COUNT RESULTS")
    log(json.dumps(summary, indent=2))
    log("Reports saved to reports/proposal_outcomes/.")


def main():
    log("Loading archived proposal quotes...")
    quotes, quote_metadata = load_quotes()

    log(f"Loaded {len(quotes)} successful quotes.")
    log("Loading and aligning archived tick events...")

    timelines, tick_stats = load_tick_events()

    results = [
        classify_quote(quote, timelines)
        for quote in quotes
    ]

    summary = summarize(
        results,
        quote_metadata,
        tick_stats,
    )

    write_reports(results, summary)


if __name__ == "__main__":
    main()
