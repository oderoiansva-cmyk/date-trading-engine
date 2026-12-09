
#!/usr/bin/env python3
"""
D.A.T.E. - Tick Dataset Coverage Audit

Read-only audit of the persistent Deriv tick archive.
Does not connect to Deriv, modify archive data, or execute trades.

Archive layout:
    tick_data/
        state.json
        YYYY-MM/
            ticks_YYYYMMDDTHHMMSSZ.csv.gz

Outputs:
    reports/tick_dataset_coverage_latest.json
    reports/tick_dataset_coverage_symbols_latest.csv
    reports/tick_dataset_daily_counts_latest.csv
"""

from __future__ import annotations

import csv
import gzip
import json
import math
import os
import re
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


EXPECTED_SYMBOLS = {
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

ARCHIVE_ROOT = Path(os.environ.get("DATE_TICK_ARCHIVE_ROOT", "tick_data"))
REPORT_DIR = Path("reports")

BATCH_NAME_PATTERN = re.compile(
    r"^ticks_(\d{8}T\d{6})Z\.csv\.gz$"
)

REQUIRED_COLUMNS = {"symbol", "epoch", "price"}

# A dataset reaches the minimum scalping history requirement when
# its first and last observations span at least 30 elapsed 24-hour periods.
MINIMUM_SCALPING_DAYS = 30
PREFERRED_SCALPING_DAYS = 90


def utc_iso(epoch: int | None) -> str | None:
    if epoch is None:
        return None
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()


def safe_float(value: str) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(result) or result <= 0:
        return None
    return result


def safe_epoch(value: str) -> int | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None

    if not math.isfinite(number) or number <= 0:
        return None

    if not number.is_integer():
        return None

    return int(number)


def batch_timestamp(path: Path) -> int | None:
    match = BATCH_NAME_PATTERN.match(path.name)
    if not match:
        return None

    try:
        parsed = datetime.strptime(
            match.group(1), "%Y%m%dT%H%M%S"
        ).replace(tzinfo=timezone.utc)
        return int(parsed.timestamp())
    except ValueError:
        return None


def empty_symbol_stats(symbol: str, nominal_interval: int) -> dict[str, Any]:
    return {
        "symbol": symbol,
        "nominal_interval_seconds": nominal_interval,
        "records": 0,
        "first_epoch": None,
        "last_epoch": None,
        "first_utc": None,
        "last_utc": None,
        "elapsed_span_days": 0.0,
        "inclusive_utc_date_span_days": 0,
        "observed_utc_dates": 0,
        "records_per_observed_utc_date_average": 0.0,
        "minimum_expected_records_at_nominal_cadence": 0,
        "estimated_missing_tick_slots": 0,
        "gap_intervals": 0,
        "largest_gap_seconds": 0,
        "irregular_interval_count": 0,
        "invalid_rows": 0,
        "unknown_symbol_rows": 0,
        "out_of_order_rows": 0,
        "daily_counts": defaultdict(int),
        "status": "NOT_QUALIFIED",
        "qualification_reason": "",
    }


def main() -> int:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)

    stats = {
        symbol: empty_symbol_stats(symbol, interval)
        for symbol, interval in EXPECTED_SYMBOLS.items()
    }

    batch_files = sorted(
        ARCHIVE_ROOT.glob("*/*.csv.gz"),
        key=lambda path: (batch_timestamp(path) or 0, path.name),
    )

    report_errors: list[str] = []
    total_batch_files = len(batch_files)
    valid_batch_files = 0
    total_compressed_bytes = 0
    total_records = 0
    malformed_batch_names = 0

    if not ARCHIVE_ROOT.exists():
        report_errors.append(
            f"Archive directory does not exist: {ARCHIVE_ROOT}"
        )

    for path in batch_files:
        generated_epoch = batch_timestamp(path)

        if generated_epoch is None:
            malformed_batch_names += 1
            report_errors.append(
                f"Invalid batch filename: {path.as_posix()}"
            )
            continue

        expected_month = datetime.fromtimestamp(
            generated_epoch, tz=timezone.utc
        ).strftime("%Y-%m")

        if path.parent.name != expected_month:
            report_errors.append(
                f"Batch is in the wrong monthly folder: {path.as_posix()}"
            )

        total_compressed_bytes += path.stat().st_size

        try:
            with gzip.open(path, "rt", newline="", encoding="utf-8") as handle:
                reader = csv.DictReader(handle)

                if not reader.fieldnames:
                    report_errors.append(
                        f"Missing CSV header: {path.as_posix()}"
                    )
                    continue

                if not REQUIRED_COLUMNS.issubset(set(reader.fieldnames)):
                    report_errors.append(
                        f"Required columns missing in {path.as_posix()}: "
                        f"{reader.fieldnames}"
                    )
                    continue

                batch_previous_key: tuple[int, str] | None = None
                batch_valid = True

                for row_number, row in enumerate(reader, start=2):
                    symbol = (row.get("symbol") or "").strip()

                    if symbol not in EXPECTED_SYMBOLS:
                        for item in stats.values():
                            item["unknown_symbol_rows"] += 1
                        continue

                    item = stats[symbol]
                    epoch = safe_epoch(row.get("epoch") or "")
                    price = safe_float(row.get("price") or "")

                    if epoch is None or price is None:
                        item["invalid_rows"] += 1
                        continue

                    key = (epoch, symbol)

                    if (
                        batch_previous_key is not None
                        and key < batch_previous_key
                    ):
                        item["out_of_order_rows"] += 1

                    batch_previous_key = key

                    previous_epoch = item["last_epoch"]

                    if previous_epoch is not None:
                        if epoch < previous_epoch:
                            item["out_of_order_rows"] += 1
                        elif epoch > previous_epoch:
                            delta = epoch - previous_epoch
                            nominal = item["nominal_interval_seconds"]

                            if delta > nominal:
                                item["gap_intervals"] += 1
                                item["largest_gap_seconds"] = max(
                                    item["largest_gap_seconds"], delta
                                )

                                # Estimate only: this assumes the nominal
                                # cadence continued throughout the interval.
                                estimated = max(
                                    0, (delta // nominal) - 1
                                )
                                item["estimated_missing_tick_slots"] += (
                                    estimated
                                )

                            if delta % nominal != 0:
                                item["irregular_interval_count"] += 1

                    if item["first_epoch"] is None:
                        item["first_epoch"] = epoch

                    if (
                        item["last_epoch"] is None
                        or epoch > item["last_epoch"]
                    ):
                        item["last_epoch"] = epoch

                    item["records"] += 1
                    item["daily_counts"][
                        datetime.fromtimestamp(
                            epoch, tz=timezone.utc
                        ).strftime("%Y-%m-%d")
                    ] += 1

                    total_records += 1

                valid_batch_files += 1

        except (OSError, EOFError, UnicodeError, csv.Error) as exc:
            batch_valid = False
            report_errors.append(
                f"Could not read {path.as_posix()}: {type(exc).__name__}: {exc}"
            )

    symbol_rows: list[dict[str, Any]] = []
    daily_rows: list[dict[str, Any]] = []

    qualified_count = 0
    preferred_count = 0
    not_qualified_count = 0
    all_observed_dates: set[str] = set()

    for symbol in EXPECTED_SYMBOLS:
        item = stats[symbol]
        first_epoch = item["first_epoch"]
        last_epoch = item["last_epoch"]
        daily_counts = item["daily_counts"]

        item["first_utc"] = utc_iso(first_epoch)
        item["last_utc"] = utc_iso(last_epoch)

        if first_epoch is not None and last_epoch is not None:
            elapsed_days = max(0.0, (last_epoch - first_epoch) / 86400)
            first_date = datetime.fromtimestamp(
                first_epoch, tz=timezone.utc
            ).date()
            last_date = datetime.fromtimestamp(
                last_epoch, tz=timezone.utc
            ).date()
            inclusive_span = (last_date - first_date).days + 1

            item["elapsed_span_days"] = round(elapsed_days, 4)
            item["inclusive_utc_date_span_days"] = inclusive_span
        else:
            elapsed_days = 0.0
            inclusive_span = 0

        observed_dates = len(daily_counts)
        item["observed_utc_dates"] = observed_dates

        if observed_dates:
            item["records_per_observed_utc_date_average"] = round(
                item["records"] / observed_dates, 2
            )

        nominal = item["nominal_interval_seconds"]
        if elapsed_days > 0:
            item["minimum_expected_records_at_nominal_cadence"] = int(
                elapsed_days * 86400 / nominal
            )

        if item["records"] == 0:
            item["status"] = "NOT_QUALIFIED"
            item["qualification_reason"] = "No valid tick records found."
            not_qualified_count += 1
        elif elapsed_days >= PREFERRED_SCALPING_DAYS:
            item["status"] = "PREFERRED_HISTORY_DEPTH"
            item["qualification_reason"] = (
                "At least 90 elapsed calendar days of tick history. "
                "This is a history-depth result, not proof of a trading edge."
            )
            preferred_count += 1
            qualified_count += 1
        elif elapsed_days >= MINIMUM_SCALPING_DAYS:
            item["status"] = "MINIMUM_HISTORY_DEPTH_MET"
            item["qualification_reason"] = (
                "At least 30 elapsed calendar days of tick history. "
                "Preferred depth is 90+ days; other quality checks still apply."
            )
            qualified_count += 1
        else:
            item["status"] = "NOT_QUALIFIED"
            item["qualification_reason"] = (
                f"Only {elapsed_days:.2f} elapsed days available; "
                f"minimum is {MINIMUM_SCALPING_DAYS} days."
            )
            not_qualified_count += 1

        for date_string, count in sorted(daily_counts.items()):
            all_observed_dates.add(date_string)
            daily_rows.append({
                "symbol": symbol,
                "utc_date": date_string,
                "tick_records": count,
                "nominal_interval_seconds": nominal,
            })

        symbol_rows.append({
            key: value
            for key, value in item.items()
            if key != "daily_counts"
        })

    # Save per-symbol coverage report.
    symbols_csv = REPORT_DIR / "tick_dataset_coverage_symbols_latest.csv"
    if symbol_rows:
        with symbols_csv.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(
                handle, fieldnames=list(symbol_rows[0].keys())
            )
            writer.writeheader()
            writer.writerows(symbol_rows)

    # Save per-symbol, per-UTC-day record counts.
    daily_csv = REPORT_DIR / "tick_dataset_daily_counts_latest.csv"
    daily_fields = [
        "symbol",
        "utc_date",
        "tick_records",
        "nominal_interval_seconds",
    ]
    with daily_csv.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=daily_fields)
        writer.writeheader()
        writer.writerows(daily_rows)

    summary = {
        "project": "D.A.T.E.",
        "report": "Tick Dataset Coverage Audit",
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "archive_root": str(ARCHIVE_ROOT),
        "read_only": True,
        "authenticated": False,
        "trading_enabled": False,
        "expected_symbols": len(EXPECTED_SYMBOLS),
        "symbols_with_records": sum(
            1 for item in stats.values() if item["records"] > 0
        ),
        "total_records": total_records,
        "batch_files_found": total_batch_files,
        "batch_files_read": valid_batch_files,
        "malformed_batch_filenames": malformed_batch_names,
        "total_compressed_archive_bytes": total_compressed_bytes,
        "observed_utc_dates_across_archive": len(all_observed_dates),
        "scalping_history_policy": {
            "minimum_elapsed_days": MINIMUM_SCALPING_DAYS,
            "preferred_elapsed_days": PREFERRED_SCALPING_DAYS,
            "qualification_basis": (
                "Elapsed time between the first and last valid tick timestamps "
                "for each instrument."
            ),
            "warning": (
                "History depth alone does not qualify a strategy or establish "
                "profitability. Integrity, continuity, validation, and "
                "out-of-sample testing remain necessary."
            ),
        },
        "qualification_summary": {
            "minimum_or_better_history_depth": qualified_count,
            "preferred_90_day_history_depth": preferred_count,
            "not_qualified": not_qualified_count,
        },
        "gap_estimation_method": (
            "For each positive interval larger than the instrument's nominal "
            "cadence, estimated slots = floor(interval / nominal cadence) - 1. "
            "This is a cadence-based estimate, not proof that a market tick "
            "was generated or missed."
        ),
        "report_errors": report_errors,
        "symbols": symbol_rows,
    }

    json_path = REPORT_DIR / "tick_dataset_coverage_latest.json"
    with json_path.open("w", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=2, allow_nan=False)

    print("D.A.T.E. - TICK DATASET COVERAGE AUDIT")
    print(f"Archive root: {ARCHIVE_ROOT}")
    print(f"Batch files found/read: {total_batch_files}/{valid_batch_files}")
    print(f"Total valid records: {total_records:,}")
    print(f"Symbols with records: {summary['symbols_with_records']}/"
          f"{len(EXPECTED_SYMBOLS)}")
    print(
        "History depth — minimum or better: "
        f"{qualified_count}; preferred 90+ days: {preferred_count}; "
        f"not qualified: {not_qualified_count}"
    )

    for item in symbol_rows:
        print(
            f"{item['symbol']}: {item['records']:,} records | "
            f"{item['elapsed_span_days']:.2f} days | "
            f"{item['observed_utc_dates']} observed UTC dates | "
            f"{item['estimated_missing_tick_slots']:,} estimated slots | "
            f"{item['status']}"
        )

    print(f"JSON report: {json_path}")
    print(f"Symbol CSV: {symbols_csv}")
    print(f"Daily CSV: {daily_csv}")

    if report_errors:
        print(f"Warnings/errors: {len(report_errors)}")
        for message in report_errors:
            print(f"WARNING: {message}")

    # Missing archive or missing symbols is a failed coverage audit.
    if not ARCHIVE_ROOT.exists() or summary["symbols_with_records"] == 0:
        return 1

    if summary["symbols_with_records"] != len(EXPECTED_SYMBOLS):
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
