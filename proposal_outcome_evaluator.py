
#!/usr/bin/env python3
"""
D.A.T.E. Phase 5B
Read-only alignment of archived Deriv proposal quotes with historical ticks.

No WebSocket connection, account authentication, proposal requests,
buy/sell calls, or trading execution are performed.
"""

from __future__ import annotations

import csv
import gzip
import json
import math
import os
import sys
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

REQUIRED_TICK_COLUMNS = {"symbol", "epoch", "price"}
PRICE_TOLERANCE = 1e-8


def utc_iso(epoch):
    return datetime.fromtimestamp(
        int(epoch), timezone.utc
    ).isoformat()


def log(message):
    print(message, flush=True)


def safe_number(value):
    try:
        number = float(value)
        if math.isfinite(number):
            return number
    except (TypeError, ValueError, OverflowError):
        pass
    return None


def safe_epoch(value):
    try:
        number = int(value)
        if number > 0 and str(number) == str(value).strip():
            return number
    except (TypeError, ValueError, OverflowError):
        pass
    return None


def load_quotes():
    if not QUOTE_ROOT.exists():
        raise FileNotFoundError(
            f"Proposal quote archive not found: {QUOTE_ROOT}"
        )

    files = sorted(QUOTE_ROOT.rglob("proposal_quotes_*.json"))

    if not files:
        raise FileNotFoundError(
            f"No timestamped proposal JSON files found in {QUOTE_ROOT}"
        )

    quotes = []
    seen_ids = set()
    duplicate_ids = 0
    malformed_records = 0
    source_files = 0

    for path in files:
        try:
            with path.open("r", encoding="utf-8") as handle:
                document = json.load(handle)
        except (OSError, json.JSONDecodeError) as exc:
            log(f"WARNING: Cannot read {path}: {exc}")
            continue

        if not isinstance(document, dict):
            continue

        source_files += 1
        records = document.get("quotes", [])

        if not isinstance(records, list):
            continue

        for record in records:
            if not isinstance(record, dict):
                malformed_records += 1
                continue

            if record.get("status") != "SUCCESS":
                continue

            symbol = str(record.get("symbol", "")).strip()
            contract_type = str(
                record.get("contract_type", "")
            ).upper()

            expiry = safe_epoch(record.get("date_expiry"))
            entry_time = safe_epoch(record.get("spot_time"))
            entry_spot = safe_number(record.get("spot"))

            if (
                symbol not in EXPECTED_SYMBOLS
                or contract_type not in {"CALL", "PUT"}
                or expiry is None
                or entry_spot is None
                or entry_spot <= 0
            ):
                malformed_records += 1
                continue

            proposal_id = record.get("proposal_id")

            if proposal_id:
                unique_key = str(proposal_id)
            else:
                unique_key = (
                    f"{path.name}|{symbol}|{contract_type}|"
                    f"{record.get('duration')}|{expiry}|{entry_spot}"
                )

            if unique_key in seen_ids:
                duplicate_ids += 1
                continue

            seen_ids.add(unique_key)

            quotes.append({
                "proposal_id": proposal_id,
                "source_file": path.name,
                "symbol": symbol,
                "contract_type": contract_type,
                "duration": record.get("duration"),
                "duration_unit": record.get("duration_unit"),
                "currency": record.get("currency"),
                "stake_amount": safe_number(
                    record.get("stake_amount")
                ),
                "ask_price": safe_number(
                    record.get("ask_price")
                ),
                "payout": safe_number(record.get("payout")),
                "entry_spot": entry_spot,
                "entry_epoch": entry_time,
                "expiry_epoch": expiry,
                "longcode": record.get("longcode"),
            })

    if not quotes:
        raise ValueError(
            "No valid successful proposal quotes were found."
        )

    metadata = {
        "source_files_found": len(files),
        "source_files_read": source_files,
        "successful_quotes_loaded": len(quotes),
        "duplicate_proposal_ids_skipped": duplicate_ids,
        "malformed_quote_records_skipped": malformed_records,
    }

    return quotes, metadata


def build_required_timestamps(quotes):
    required = defaultdict(set)

    for quote in quotes:
        symbol = quote["symbol"]
        required[symbol].add(quote["expiry_epoch"])

        if quote["entry_epoch"] is not None:
            required[symbol].add(quote["entry_epoch"])

    return required


def load_required_ticks(required):
    """
    Scan every compressed tick batch.

    Only retain timestamps needed by proposal quotes. Track the maximum
    archived epoch per symbol to distinguish pending from unmatched.
    """

    if not TICK_ROOT.exists():
        raise FileNotFoundError(
            f"Tick archive not found: {TICK_ROOT}"
        )

    files = sorted(TICK_ROOT.rglob("ticks_*.csv.gz"))

    if not files:
        raise FileNotFoundError(
            f"No compressed tick batches found in {TICK_ROOT}"
        )

    latest_epoch = {}
    matched_prices = defaultdict(set)

    stats = {
        "batch_files_found": len(files),
        "batch_files_read": 0,
        "valid_tick_rows": 0,
        "invalid_tick_rows": 0,
        "unknown_symbol_rows": 0,
        "exact_duplicate_rows_for_requested_times": 0,
        "conflicting_prices_at_requested_timestamp": 0,
    }

    for path in files:
        try:
            with gzip.open(
                path, "rt", encoding="utf-8", newline=""
            ) as handle:
                reader = csv.DictReader(handle)

                if not reader.fieldnames:
                    log(f"WARNING: Empty tick batch: {path}")
                    continue

                if not REQUIRED_TICK_COLUMNS.issubset(
                    set(reader.fieldnames)
                ):
                    log(f"WARNING: Invalid tick header: {path}")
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

                    previous_latest = latest_epoch.get(symbol)

                    if (
                        previous_latest is None
                        or epoch > previous_latest
                    ):
                        latest_epoch[symbol] = epoch

                    if epoch not in required.get(symbol, set()):
                        continue

                    price_set = matched_prices[(symbol, epoch)]

                    if price in price_set:
                        stats[
                            "exact_duplicate_rows_for_requested_times"
                        ] += 1
                    else:
                        if price_set:
                            stats[
                                "conflicting_prices_at_requested_timestamp"
                            ] += 1

                        price_set.add(price)

        except (OSError, EOFError, gzip.BadGzipFile) as exc:
            log(f"WARNING: Cannot read batch {path}: {exc}")

    return latest_epoch, matched_prices, stats


def classify_quote(quote, latest_epoch, matched_prices):
    symbol = quote["symbol"]
    expiry = quote["expiry_epoch"]
    entry_spot = quote["entry_spot"]
    contract_type = quote["contract_type"]

    latest = latest_epoch.get(symbol)
    expiry_prices = matched_prices.get((symbol, expiry), set())

    result = {
        **quote,
        "expiry_utc": utc_iso(expiry),
        "latest_archived_epoch": latest,
        "latest_archived_utc": (
            utc_iso(latest) if latest else None
        ),
        "expiry_tick_price": None,
        "price_change": None,
        "price_change_percent": None,
        "directional_outcome": None,
        "settlement_outcome": None,
        "entry_tick_price": None,
        "entry_tick_match": "NOT_CHECKED",
        "entry_spot_difference": None,
        "expiry_match_status": None,
        "gross_payout_if_won": None,
        "net_result_if_won": None,
        "net_result_if_lost": None,
        "settlement_rule_source": None,
    }

    # Check the entry timestamp independently.
    entry_epoch = quote["entry_epoch"]

    if entry_epoch is not None:
        entry_prices = matched_prices.get(
            (symbol, entry_epoch), set()
        )

        if len(entry_prices) == 1:
            archived_entry = next(iter(entry_prices))
            result["entry_tick_price"] = archived_entry
            difference = archived_entry - entry_spot
            result["entry_spot_difference"] = difference

            if math.isclose(
                archived_entry,
                entry_spot,
                rel_tol=0,
                abs_tol=PRICE_TOLERANCE,
            ):
                result["entry_tick_match"] = "MATCH"
            else:
                result["entry_tick_match"] = "PRICE_DIFFERENCE"

        elif len(entry_prices) > 1:
            result["entry_tick_match"] = "AMBIGUOUS"

        elif latest is not None and latest < entry_epoch:
            result["entry_tick_match"] = "ARCHIVE_NOT_REACHED"

        else:
            result["entry_tick_match"] = "NO_EXACT_ENTRY_TICK"

    # Exact expiry timestamp is mandatory.
    if latest is None or latest < expiry:
        result["expiry_match_status"] = "PENDING_ARCHIVE_COVERAGE"
        return result

    if not expiry_prices:
        result["expiry_match_status"] = "UNMATCHED"
        return result

    if len(expiry_prices) > 1:
        result["expiry_match_status"] = "AMBIGUOUS"
        return result

    expiry_price = next(iter(expiry_prices))

    result["expiry_match_status"] = "MATCHED"
    result["expiry_tick_price"] = expiry_price

    change = expiry_price - entry_spot
    result["price_change"] = change

    if entry_spot != 0:
        result["price_change_percent"] = (
            change / entry_spot
        ) * 100

    # Deriv proposal longcodes explicitly state strict higher/lower.
    longcode = str(quote.get("longcode") or "").lower()

    if "strictly higher" in longcode:
        rule = "STRICTLY_HIGHER"
    elif "strictly lower" in longcode:
        rule = "STRICTLY_LOWER"
    else:
        rule = None

    result["settlement_rule_source"] = (
        "PROPOSAL_LONGCODE" if rule else "NOT_CONFIRMED"
    )

    if rule == "STRICTLY_HIGHER":
        won = expiry_price > entry_spot
    elif rule == "STRICTLY_LOWER":
        won = expiry_price < entry_spot
    else:
        won = None

    if expiry_price == entry_spot:
        result["directional_outcome"] = "NO_CHANGE"
    elif expiry_price > entry_spot:
        result["directional_outcome"] = "UP"
    else:
        result["directional_outcome"] = "DOWN"

    if won is None:
        result["settlement_outcome"] = "RULE_NOT_CONFIRMED"
        return result

    result["settlement_outcome"] = "WIN" if won else "LOSS"

    ask = quote["ask_price"]
    payout = quote["payout"]

    if ask is not None and payout is not None:
        result["gross_payout_if_won"] = payout
        result["net_result_if_won"] = payout - ask
        result["net_result_if_lost"] = -ask

    return result


def write_reports(results, metadata, tick_stats):
    REPORT_ROOT.mkdir(parents=True, exist_ok=True)

    counts = defaultdict(int)
    for item in results:
        counts[item["expiry_match_status"]] += 1

    matched = [
        item for item in results
        if item["expiry_match_status"] == "MATCHED"
    ]

    settled = [
        item for item in matched
        if item["settlement_outcome"] in {"WIN", "LOSS"}
    ]

    wins = sum(
        item["settlement_outcome"] == "WIN"
        for item in settled
    )
    losses = sum(
        item["settlement_outcome"] == "LOSS"
        for item in settled
    )

    known_pnl = [
        item for item in settled
        if item["net_result_if_won"] is not None
    ]

    hypothetical_net = sum(
        (
            item["net_result_if_won"]
            if item["settlement_outcome"] == "WIN"
            else item["net_result_if_lost"]
        )
        for item in known_pnl
    )

    generated = datetime.now(timezone.utc).isoformat()

    summary = {
        "generated_at_utc": generated,
        "engine": "D.A.T.E. Proposal Outcome Evaluator",
        "phase": "5B",
        "quotes_loaded": len(results),
        "expiry_matched": counts["MATCHED"],
        "pending_archive_coverage": counts[
            "PENDING_ARCHIVE_COVERAGE"
        ],
        "unmatched_exact_expiry": counts["UNMATCHED"],
        "ambiguous_expiry": counts["AMBIGUOUS"],
        "settled_directional_quotes": len(settled),
        "directional_wins": wins,
        "directional_losses": losses,
        "directional_win_rate_percent": (
            round(100 * wins / len(settled), 4)
            if settled else None
        ),
        "quotes_with_known_hypothetical_pnl": len(known_pnl),
        "hypothetical_net_if_all_quotes_taken": (
            round(hypothetical_net, 8)
            if known_pnl else None
        ),
        "entry_tick_matches": sum(
            item["entry_tick_match"] == "MATCH"
            for item in results
        ),
        "entry_tick_price_differences": sum(
            item["entry_tick_match"] == "PRICE_DIFFERENCE"
            for item in results
        ),
        "entry_ticks_not_exactly_matched": sum(
            item["entry_tick_match"] not in {
                "MATCH", "PRICE_DIFFERENCE"
            }
            for item in results
        ),
        "quote_source_metadata": metadata,
        "tick_archive_scan": tick_stats,
        "authenticated": False,
        "new_deriv_requests": 0,
        "buy_calls": 0,
        "sell_calls": 0,
        "trading_enabled": False,
        "execution_enabled": False,
        "read_only": True,
        "important_note": (
            "Historical directional and hypothetical payout analysis only. "
            "This does not establish strategy profitability, executable "
            "prices, or future performance. Only exact expiry timestamps "
            "are accepted. No interpolation or nearest-tick substitution."
        ),
    }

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
        "currency",
        "stake_amount",
        "ask_price",
        "payout",
        "entry_spot",
        "entry_epoch",
        "expiry_epoch",
        "expiry_utc",
        "latest_archived_epoch",
        "latest_archived_utc",
        "expiry_match_status",
        "entry_tick_match",
        "entry_tick_price",
        "entry_spot_difference",
        "expiry_tick_price",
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

    log("==========================================")
    log("D.A.T.E. PHASE 5B EVALUATION COMPLETE")
    log(json.dumps(summary, indent=2))

    return summary


def main():
    log("Loading archived proposal quote snapshots...")
    quotes, quote_metadata = load_quotes()

    required = build_required_timestamps(quotes)

    log(
        f"Loaded {len(quotes)} quotes. "
        "Scanning archived tick batches..."
    )

    latest_epoch, matched_prices, tick_stats = (
        load_required_ticks(required)
    )

    results = [
        classify_quote(
            quote,
            latest_epoch,
            matched_prices,
        )
        for quote in quotes
    ]

    summary = write_reports(
        results,
        quote_metadata,
        tick_stats,
    )

    if tick_stats["invalid_tick_rows"] > 0:
        log(
            "WARNING: Invalid tick rows were encountered. "
            "Review the integrity audit."
        )

    if tick_stats["conflicting_prices_at_requested_timestamp"] > 0:
        log(
            "WARNING: Conflicting prices exist at requested "
            "timestamps. Affected outcomes are marked AMBIGUOUS."
        )

    log(
        "Reports saved under reports/proposal_outcomes/."
    )

    if summary["expiry_matched"] == 0:
        log(
            "WARNING: No exact expiry matches were found. "
            "Review archive coverage and quote timestamps."
        )


if __name__ == "__main__":
    main()
