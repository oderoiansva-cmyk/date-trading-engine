
#!/usr/bin/env python3
"""Read-only integrity audit for the D.A.T.E. historical tick archive."""

from __future__ import annotations

import csv
import gzip
import json
import math
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ARCHIVE_ROOT = Path(os.getenv("DATE_TICK_ARCHIVE_ROOT", "tick_data"))
REPORT_ROOT = Path("reports")
STATE_PATH = ARCHIVE_ROOT / "state.json"

EXPECTED_SYMBOLS = [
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

# Nominal observed tick intervals from the pilot.
EXPECTED_INTERVAL_SECONDS = {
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

EXPECTED_COLUMNS = ["symbol", "epoch", "price"]
MAX_EXAMPLES = 100
BATCH_PATTERN = re.compile(
    r"^ticks_(\d{8}T\d{6}Z)\.csv\.gz$"
)


def utc_iso(epoch):
    return datetime.fromtimestamp(
        int(epoch),
        timezone.utc
    ).isoformat()


def add_example(collection, value):
    if len(collection) < MAX_EXAMPLES:
        collection.append(value)


def load_state():
    if not STATE_PATH.exists():
        return None, ["Archive state.json is missing."]

    try:
        with STATE_PATH.open("r", encoding="utf-8") as handle:
            state = json.load(handle)

        if not isinstance(state, dict):
            raise ValueError("State must be a JSON object.")

        symbols = state.get("symbols")

        if not isinstance(symbols, dict):
            raise ValueError("State has no valid symbols object.")

        parsed = {}

        for symbol, timestamp in symbols.items():
            if symbol not in EXPECTED_SYMBOLS:
                continue

            parsed[symbol] = int(timestamp)

            if parsed[symbol] <= 0:
                raise ValueError(
                    f"Invalid state timestamp for {symbol}."
                )

        return parsed, []

    except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
        return None, [f"Could not read archive state: {exc}"]


def audit_batch(path, archive_root, symbol_records, exact_records):
    result = {
        "file": str(path.relative_to(archive_root)),
        "rows": 0,
        "invalid_rows": 0,
        "unknown_symbols": 0,
        "exact_duplicate_records": 0,
        "non_chronological_rows": 0,
        "misplaced_batch": False,
        "errors": [],
        "first_epoch": None,
        "last_epoch": None,
        "compressed_bytes": path.stat().st_size,
    }

    match = BATCH_PATTERN.match(path.name)

    if not match:
        result["misplaced_batch"] = True
        result["errors"].append(
            "Filename does not match ticks_YYYYMMDDTHHMMSSZ.csv.gz."
        )
        return result

    try:
        generated = datetime.strptime(
            match.group(1),
            "%Y%m%dT%H%M%SZ"
        ).replace(tzinfo=timezone.utc)

        expected_folder = generated.strftime("%Y-%m")

        if path.parent.name != expected_folder:
            result["misplaced_batch"] = True
            result["errors"].append(
                f"Batch folder is {path.parent.name}; "
                f"expected {expected_folder} from filename."
            )

    except ValueError as exc:
        result["misplaced_batch"] = True
        result["errors"].append(
            f"Invalid batch timestamp in filename: {exc}"
        )
        return result

    previous_key = None

    try:
        with gzip.open(
            path,
            "rt",
            encoding="utf-8",
            newline=""
        ) as handle:
            reader = csv.DictReader(handle)

            if reader.fieldnames != EXPECTED_COLUMNS:
                result["errors"].append(
                    f"Header mismatch: expected {EXPECTED_COLUMNS}, "
                    f"received {reader.fieldnames}."
                )
                return result

            for line_number, row in enumerate(reader, start=2):
                result["rows"] += 1

                try:
                    symbol = row["symbol"].strip()
                    epoch = int(row["epoch"])
                    price = float(row["price"])

                    if symbol not in EXPECTED_SYMBOLS:
                        result["unknown_symbols"] += 1
                        raise ValueError(
                            f"Unexpected symbol: {symbol}"
                        )

                    if epoch <= 0:
                        raise ValueError("Epoch must be positive.")

                    datetime.fromtimestamp(
                        epoch,
                        timezone.utc
                    )

                    if not math.isfinite(price) or price <= 0:
                        raise ValueError(
                            "Price must be finite and positive."
                        )

                except (
                    TypeError,
                    ValueError,
                    KeyError,
                    OverflowError,
                    OSError
                ) as exc:
                    result["invalid_rows"] += 1
                    add_example(
                        result["errors"],
                        f"Line {line_number}: {exc}"
                    )
                    continue

                key = (epoch, symbol)

                if previous_key is not None and key < previous_key:
                    result["non_chronological_rows"] += 1
                    add_example(
                        result["errors"],
                        f"Line {line_number}: batch ordering violation."
                    )

                previous_key = key

                record = (symbol, epoch, price)

                if record in exact_records:
                    result["exact_duplicate_records"] += 1
                    add_example(
                        result["errors"],
                        f"Line {line_number}: exact duplicate "
                        f"record {record}."
                    )
                else:
                    exact_records.add(record)

                symbol_records[symbol].append((epoch, price))

                if result["first_epoch"] is None:
                    result["first_epoch"] = epoch

                result["last_epoch"] = epoch

    except (OSError, EOFError, gzip.BadGzipFile, csv.Error, UnicodeError) as exc:
        result["errors"].append(
            f"Compressed CSV read error: {exc}"
        )

    if result["rows"] == 0:
        result["errors"].append(
            "Batch contains no tick records."
        )

    return result


def audit_symbol(symbol, records, state):
    records.sort(key=lambda item: item[0])

    cadence = EXPECTED_INTERVAL_SECONDS[symbol]
    intervals = Counter()

    result = {
        "symbol": symbol,
        "expected_interval_seconds": cadence,
        "records": len(records),
        "first_epoch": records[0][0] if records else None,
        "last_epoch": records[-1][0] if records else None,
        "first_utc": utc_iso(records[0][0]) if records else None,
        "last_utc": utc_iso(records[-1][0]) if records else None,
        "repeated_timestamp_groups": 0,
        "records_sharing_timestamps": 0,
        "gap_count": 0,
        "estimated_missing_ticks": 0,
        "irregular_interval_count": 0,
        "interval_frequency_seconds": {},
        "gap_examples": [],
        "state_timestamp": state.get(symbol) if state else None,
        "state_matches_archive": None,
        "errors": [],
    }

    if not records:
        result["errors"].append(
            "No archived records found for this symbol."
        )
        return result

    timestamp_counts = Counter(
        epoch for epoch, _ in records
    )

    result["repeated_timestamp_groups"] = sum(
        1 for count in timestamp_counts.values() if count > 1
    )

    result["records_sharing_timestamps"] = sum(
        count for count in timestamp_counts.values() if count > 1
    )

    previous_epoch = None

    for epoch, price in records:
        if previous_epoch is not None:
            difference = epoch - previous_epoch

            if difference == 0:
                # Multiple ticks at the same second are permitted.
                continue

            if difference < 0:
                result["errors"].append(
                    "Negative interval after chronological sorting."
                )
                continue

            intervals[difference] += 1

            if difference > cadence:
                result["gap_count"] += 1

                if difference % cadence == 0:
                    missing = difference // cadence - 1
                else:
                    missing = max(
                        0,
                        round(difference / cadence) - 1
                    )
                    result["irregular_interval_count"] += 1

                result["estimated_missing_ticks"] += missing

                add_example(
                    result["gap_examples"],
                    {
                        "previous_epoch": previous_epoch,
                        "previous_utc": utc_iso(previous_epoch),
                        "current_epoch": epoch,
                        "current_utc": utc_iso(epoch),
                        "interval_seconds": difference,
                        "nominal_interval_seconds": cadence,
                        "estimated_missing_ticks": missing,
                    }
                )

            elif difference % cadence != 0:
                result["irregular_interval_count"] += 1

        previous_epoch = epoch

    result["interval_frequency_seconds"] = {
        str(seconds): count
        for seconds, count in sorted(intervals.items())
    }

    if state is None:
        result["errors"].append(
            "Could not compare archive state."
        )
    else:
        state_timestamp = state.get(symbol)
        archive_timestamp = records[-1][0]

        result["state_matches_archive"] = (
            state_timestamp == archive_timestamp
        )

        if state_timestamp is None:
            result["errors"].append(
                "Symbol is missing from state.json."
            )
        elif state_timestamp != archive_timestamp:
            result["errors"].append(
                "State timestamp does not match latest archived tick."
            )

    return result


def main():
    REPORT_ROOT.mkdir(parents=True, exist_ok=True)

    report = {
        "engine": "D.A.T.E. Tick Archive Integrity Audit",
        "generated_at_utc": datetime.now(
            timezone.utc
        ).isoformat(),
        "archive_root": str(ARCHIVE_ROOT),
        "read_only": True,
        "authenticated": False,
        "trading_enabled": False,
        "expected_symbols": EXPECTED_SYMBOLS,
        "nominal_tick_intervals_seconds": EXPECTED_INTERVAL_SECONDS,
        "duplicate_policy": (
            "Repeated timestamps are permitted. An exact duplicate "
            "requires the same symbol, epoch, and price."
        ),
        "gap_policy": (
            "Report observed interval gaps and estimated missing ticks. "
            "Never interpolate or modify archived data."
        ),
        "files_scanned": 0,
        "symbols_scanned": 0,
        "total_records": 0,
        "invalid_rows": 0,
        "unknown_symbols": 0,
        "exact_duplicate_records": 0,
        "non_chronological_rows": 0,
        "misplaced_batches": 0,
        "gap_count": 0,
        "estimated_missing_ticks": 0,
        "irregular_interval_count": 0,
        "repeated_timestamp_groups": 0,
        "records_sharing_timestamps": 0,
        "missing_expected_symbols": [],
        "file_results": [],
        "symbol_results": [],
        "state_errors": [],
        "status": "FAIL",
        "status_note": "",
    }

    files = (
        sorted(ARCHIVE_ROOT.glob("????-??/ticks_*.csv.gz"))
        if ARCHIVE_ROOT.exists()
        else []
    )

    report["files_scanned"] = len(files)

    state, state_errors = load_state()
    report["state_errors"] = state_errors

    symbol_records = defaultdict(list)
    exact_records = set()

    for path in files:
        result = audit_batch(
            path,
            ARCHIVE_ROOT,
            symbol_records,
            exact_records
        )
        report["file_results"].append(result)

        for key in (
            "invalid_rows",
            "unknown_symbols",
            "exact_duplicate_records",
            "non_chronological_rows",
        ):
            report[key] += result[key]

        if result["misplaced_batch"]:
            report["misplaced_batches"] += 1

    report["symbols_scanned"] = len(symbol_records)

    report["missing_expected_symbols"] = [
        symbol for symbol in EXPECTED_SYMBOLS
        if not symbol_records[symbol]
    ]

    for symbol in EXPECTED_SYMBOLS:
        result = audit_symbol(
            symbol,
            symbol_records[symbol],
            state
        )

        report["symbol_results"].append(result)

        for key in (
            "records",
            "gap_count",
            "estimated_missing_ticks",
            "irregular_interval_count",
            "repeated_timestamp_groups",
            "records_sharing_timestamps",
        ):
            destination = (
                "total_records" if key == "records" else key
            )
            report[destination] += result[key]

    state_mismatches = sum(
        1
        for item in report["symbol_results"]
        if item["state_matches_archive"] is False
    )

    symbol_errors = sum(
        len(item["errors"])
        for item in report["symbol_results"]
    )

    file_errors = sum(
        len(item["errors"])
        for item in report["file_results"]
    )

    hard_errors = (
        report["invalid_rows"]
        + report["unknown_symbols"]
        + report["exact_duplicate_records"]
        + report["non_chronological_rows"]
        + report["misplaced_batches"]
        + state_mismatches
        + len(state_errors)
        + len(report["missing_expected_symbols"])
    )

    if not files:
        report["status"] = "FAIL"
        report["status_note"] = (
            "No compressed monthly tick archive batches were found."
        )

    elif hard_errors or symbol_errors or file_errors:
        report["status"] = "FAIL"
        report["status_note"] = (
            "One or more structural, archive, or state checks failed. "
            "Review the detailed results. Archive data was not changed."
        )

    elif (
        report["gap_count"]
        or report["irregular_interval_count"]
    ):
        report["status"] = "PASS_WITH_GAPS"
        report["status_note"] = (
            "Structural checks passed. Observed tick gaps or irregular "
            "intervals were found and reported without filling them."
        )

    else:
        report["status"] = "PASS"
        report["status_note"] = (
            "All structural checks passed. No interval gaps detected."
        )

    json_path = REPORT_ROOT / "tick_archive_integrity_latest.json"
    csv_path = REPORT_ROOT / "tick_archive_integrity_symbols_latest.csv"

    json_path.write_text(
        json.dumps(report, indent=2, allow_nan=False),
        encoding="utf-8"
    )

    columns = [
        "symbol",
        "expected_interval_seconds",
        "records",
        "first_utc",
        "last_utc",
        "repeated_timestamp_groups",
        "records_sharing_timestamps",
        "gap_count",
        "estimated_missing_ticks",
        "irregular_interval_count",
        "state_timestamp",
        "state_matches_archive",
    ]

    with csv_path.open(
        "w",
        encoding="utf-8",
        newline=""
    ) as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=columns
        )
        writer.writeheader()

        for item in report["symbol_results"]:
            writer.writerow({
                key: item.get(key)
                for key in columns
            })

    print("========================================")
    print("D.A.T.E. TICK ARCHIVE INTEGRITY AUDIT")
    print("========================================")

    for key in (
        "status",
        "files_scanned",
        "symbols_scanned",
        "total_records",
        "invalid_rows",
        "unknown_symbols",
        "exact_duplicate_records",
        "non_chronological_rows",
        "misplaced_batches",
        "gap_count",
        "estimated_missing_ticks",
        "irregular_interval_count",
        "repeated_timestamp_groups",
        "records_sharing_timestamps",
    ):
        print(f"{key}: {report[key]}")

    print(report["status_note"])
    print(f"JSON report: {json_path}")
    print(f"Symbol CSV report: {csv_path}")

    return 1 if report["status"] == "FAIL" else 0


if __name__ == "__main__":
    sys.exit(main())
