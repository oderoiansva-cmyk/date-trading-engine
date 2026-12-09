
#!/usr/bin/env python3
"""Read-only historical coverage audit for D.A.T.E. candle archives."""

from __future__ import annotations

import csv
import json
import math
import os
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ARCHIVE_ROOT = Path(os.getenv("DATE_ARCHIVE_ROOT", "data"))
REPORT_ROOT = Path("reports")
GRANULARITY = 60
EXPECTED_COLUMNS = ["epoch", "open", "high", "low", "close"]


def utc_datetime(epoch):
    return datetime.fromtimestamp(epoch, tz=timezone.utc)


def utc_iso(epoch):
    return utc_datetime(epoch).isoformat()


def inspect_symbol(symbol, paths):
    epochs_in_archive_order = []
    invalid_rows = 0
    invalid_ohlc_rows = 0
    misplaced_month_rows = 0
    file_errors = []

    for path in sorted(paths):
        try:
            with path.open(
                "r", encoding="utf-8-sig", newline=""
            ) as handle:
                reader = csv.DictReader(handle)

                if reader.fieldnames != EXPECTED_COLUMNS:
                    file_errors.append({
                        "file": str(path),
                        "error": "CSV header mismatch",
                        "actual_header": reader.fieldnames
                    })
                    continue

                for line_number, row in enumerate(reader, start=2):
                    try:
                        epoch = int(row["epoch"])
                        values = {
                            key: float(row[key])
                            for key in ("open", "high", "low", "close")
                        }

                        if epoch <= 0:
                            raise ValueError("Non-positive epoch")

                        if not all(
                            math.isfinite(value) and value > 0
                            for value in values.values()
                        ):
                            raise ValueError(
                                "OHLC values must be finite and positive"
                            )

                    except (ValueError, TypeError, KeyError, OverflowError):
                        invalid_rows += 1
                        continue

                    if (
                        values["high"] < max(
                            values["open"],
                            values["close"],
                            values["low"]
                        )
                        or values["low"] > min(
                            values["open"],
                            values["close"],
                            values["high"]
                        )
                    ):
                        invalid_ohlc_rows += 1

                    actual_month = utc_datetime(epoch).strftime("%Y-%m")
                    if actual_month != path.parent.name:
                        misplaced_month_rows += 1

                    epochs_in_archive_order.append(epoch)

        except (OSError, csv.Error, UnicodeError) as exc:
            file_errors.append({
                "file": str(path),
                "error": str(exc)
            })

    if not epochs_in_archive_order:
        return {
            "symbol": symbol,
            "files": len(paths),
            "rows": 0,
            "invalid_rows": invalid_rows,
            "invalid_ohlc_rows": invalid_ohlc_rows,
            "misplaced_month_rows": misplaced_month_rows,
            "file_errors": file_errors,
            "status": "NO_VALID_DATA"
        }

    # Preserve source order for chronology checks.
    out_of_order_count = 0
    previous = None

    for epoch in epochs_in_archive_order:
        if previous is not None and epoch < previous:
            out_of_order_count += 1
        previous = epoch

    frequency = Counter(epochs_in_archive_order)
    duplicate_count = sum(
        count - 1 for count in frequency.values() if count > 1
    )

    unique_epochs = sorted(frequency)
    first_epoch = unique_epochs[0]
    last_epoch = unique_epochs[-1]

    intervals = []
    gap_events = []
    irregular_intervals = 0
    missing_minute_slots = 0

    for previous_epoch, current_epoch in zip(
        unique_epochs, unique_epochs[1:]
    ):
        difference = current_epoch - previous_epoch
        intervals.append(difference)

        if difference % GRANULARITY != 0:
            irregular_intervals += 1

        elif difference > GRANULARITY:
            missing = difference // GRANULARITY - 1
            missing_minute_slots += missing

            gap_events.append({
                "previous_utc": utc_iso(previous_epoch),
                "current_utc": utc_iso(current_epoch),
                "interval_seconds": difference,
                "missing_minute_slots": missing
            })

    span_seconds = last_epoch - first_epoch

    if span_seconds % GRANULARITY == 0:
        expected_slots = span_seconds // GRANULARITY + 1
        coverage_percentage = (
            len(unique_epochs) / expected_slots * 100
            if expected_slots else 0
        )
    else:
        expected_slots = None
        coverage_percentage = None

    observed_dates = {
        utc_datetime(epoch).date().isoformat()
        for epoch in unique_epochs
    }

    daily_counts = Counter(
        utc_datetime(epoch).date().isoformat()
        for epoch in unique_epochs
    )

    complete_utc_days = []

    for day, count in sorted(daily_counts.items()):
        if count != 1440:
            continue

        day_start = datetime.strptime(
            day, "%Y-%m-%d"
        ).replace(tzinfo=timezone.utc)

        day_start_epoch = int(day_start.timestamp())

        day_epochs = {
            epoch for epoch in unique_epochs
            if day_start_epoch <= epoch < day_start_epoch + 86400
        }

        if (
            len(day_epochs) == 1440
            and min(day_epochs) == day_start_epoch
            and max(day_epochs) == day_start_epoch + 86340
        ):
            complete_utc_days.append(day)

    max_gap_seconds = max(intervals) if intervals else 0

    longest_gap = None

    if max_gap_seconds > GRANULARITY:
        index = intervals.index(max_gap_seconds)
        longest_gap = {
            "previous_utc": utc_iso(unique_epochs[index]),
            "current_utc": utc_iso(unique_epochs[index + 1]),
            "interval_seconds": max_gap_seconds,
            "missing_minute_slots": (
                max_gap_seconds // GRANULARITY - 1
            )
        }

    status = (
        "DATA_ISSUES_DETECTED"
        if (
            invalid_rows
            or invalid_ohlc_rows
            or misplaced_month_rows
            or out_of_order_count
            or duplicate_count
            or irregular_intervals
            or file_errors
        )
        else (
            "COVERAGE_GAPS_DETECTED"
            if missing_minute_slots
            else "CONTIGUOUS"
        )
    )

    return {
        "symbol": symbol,
        "files": len(paths),
        "rows": len(epochs_in_archive_order),
        "unique_candles": len(unique_epochs),
        "invalid_rows": invalid_rows,
        "invalid_ohlc_rows": invalid_ohlc_rows,
        "misplaced_month_rows": misplaced_month_rows,
        "duplicate_timestamps": duplicate_count,
        "out_of_order_timestamps": out_of_order_count,
        "irregular_intervals": irregular_intervals,
        "first_epoch": first_epoch,
        "first_utc": utc_iso(first_epoch),
        "last_epoch": last_epoch,
        "last_utc": utc_iso(last_epoch),
        "span_seconds": span_seconds,
        "span_days": round(span_seconds / 86400, 4),
        "expected_minute_slots": expected_slots,
        "missing_minute_slots": missing_minute_slots,
        "coverage_percentage": (
            round(coverage_percentage, 4)
            if coverage_percentage is not None else None
        ),
        "observed_calendar_days": len(observed_dates),
        "complete_utc_days": complete_utc_days,
        "complete_utc_day_count": len(complete_utc_days),
        "longest_interval_seconds": max_gap_seconds,
        "longest_gap": longest_gap,
        "gap_event_count": len(gap_events),
        "gap_examples": gap_events[:100],
        "file_errors": file_errors,
        "status": status
    }


def main():
    REPORT_ROOT.mkdir(parents=True, exist_ok=True)

    files = (
        sorted(ARCHIVE_ROOT.glob("*/*.csv"))
        if ARCHIVE_ROOT.exists()
        else []
    )

    grouped = defaultdict(list)

    for path in files:
        grouped[path.stem].append(path)

    symbol_results = [
        inspect_symbol(symbol, paths)
        for symbol, paths in sorted(grouped.items())
    ]

    total_rows = sum(item.get("rows", 0) for item in symbol_results)
    total_unique = sum(
        item.get("unique_candles", 0) for item in symbol_results
    )
    total_missing = sum(
        item.get("missing_minute_slots", 0) for item in symbol_results
    )

    report = {
        "engine": "D.A.T.E. Historical Dataset Coverage Audit",
        "generated_at_utc": datetime.now(
            timezone.utc
        ).isoformat(),
        "archive_root": str(ARCHIVE_ROOT),
        "granularity_seconds": GRANULARITY,
        "read_only": True,
        "authenticated": False,
        "trading_enabled": False,
        "qualification_thresholds_defined": False,
        "files_scanned": len(files),
        "symbols_scanned": len(symbol_results),
        "total_rows": total_rows,
        "total_unique_candles": total_unique,
        "total_missing_minute_slots": total_missing,
        "symbols_with_data_issues": sum(
            item["status"] == "DATA_ISSUES_DETECTED"
            for item in symbol_results
        ),
        "symbols_with_coverage_gaps": sum(
            item["status"] == "COVERAGE_GAPS_DETECTED"
            for item in symbol_results
        ),
        "symbols_contiguous": sum(
            item["status"] == "CONTIGUOUS"
            for item in symbol_results
        ),
        "symbol_results": symbol_results,
        "policy": (
            "This report measures historical coverage only. "
            "It does not qualify instruments for trading or "
            "fill missing candle data."
        )
    }

    json_path = REPORT_ROOT / "dataset_coverage_latest.json"
    csv_path = REPORT_ROOT / "dataset_coverage_symbols_latest.csv"

    json_path.write_text(
        json.dumps(report, indent=2),
        encoding="utf-8"
    )

    columns = [
        "symbol",
        "files",
        "rows",
        "unique_candles",
        "first_utc",
        "last_utc",
        "span_days",
        "expected_minute_slots",
        "missing_minute_slots",
        "coverage_percentage",
        "observed_calendar_days",
        "complete_utc_day_count",
        "longest_interval_seconds",
        "gap_event_count",
        "invalid_rows",
        "invalid_ohlc_rows",
        "duplicate_timestamps",
        "out_of_order_timestamps",
        "irregular_intervals",
        "status"
    ]

    with csv_path.open(
        "w", encoding="utf-8", newline=""
    ) as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=columns,
            extrasaction="ignore"
        )
        writer.writeheader()
        writer.writerows(symbol_results)

    print("========================================")
    print("D.A.T.E. DATASET COVERAGE AUDIT")
    print("========================================")
    print(f"Files scanned: {len(files)}")
    print(f"Symbols scanned: {len(symbol_results)}")
    print(f"Total rows: {total_rows}")
    print(f"Unique candles: {total_unique}")
    print(f"Missing minute slots: {total_missing}")
    print(f"JSON report: {json_path}")
    print(f"Symbol CSV report: {csv_path}")
    print("Read-only: True")
    print("Trading enabled: False")


if __name__ == "__main__":
    main()
