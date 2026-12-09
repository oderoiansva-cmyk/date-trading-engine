
#!/usr/bin/env python3
"""Read-only integrity audit for the D.A.T.E. monthly candle archive."""

from __future__ import annotations

import csv
import json
import math
import os
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ARCHIVE_ROOT = Path(os.getenv("DATE_ARCHIVE_ROOT", "data"))
REPORT_ROOT = Path("reports")
EXPECTED_COLUMNS = ["epoch", "open", "high", "low", "close"]
GRANULARITY = 60
MAX_EXAMPLES = 100


def utc_iso(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()


def audit_file(path: Path, archive_root: Path, global_seen: dict[str, set[int]]) -> dict:
    symbol = path.stem
    result = {
        "file": str(path.relative_to(archive_root)),
        "symbol": symbol,
        "rows": 0,
        "parsed_rows": 0,
        "invalid_rows": 0,
        "duplicate_timestamps": 0,
        "non_increasing_timestamps": 0,
        "invalid_ohlc_rows": 0,
        "misplaced_month_rows": 0,
        "irregular_intervals": 0,
        "gap_count": 0,
        "missing_minute_slots": 0,
        "first_epoch": None,
        "last_epoch": None,
        "errors": [],
        "gaps": [],
        "interval_frequency": {},
    }

    intervals = Counter()
    previous_epoch = None
    seen_in_file = set()
    seen_global = global_seen[symbol]

    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)

            if reader.fieldnames != EXPECTED_COLUMNS:
                result["errors"].append(
                    f"Header mismatch: expected {EXPECTED_COLUMNS}, "
                    f"got {reader.fieldnames}"
                )
                return result

            for line_number, row in enumerate(reader, start=2):
                result["rows"] += 1

                try:
                    epoch = int(row["epoch"])
                    values = {
                        name: float(row[name])
                        for name in ("open", "high", "low", "close")
                    }

                    if epoch <= 0:
                        raise ValueError("epoch must be positive")

                    try:
                        datetime.fromtimestamp(epoch, tz=timezone.utc)
                    except (OverflowError, OSError, ValueError) as exc:
                        raise ValueError(
                            "epoch outside supported UTC date range"
                        ) from exc

                    if not all(
                        math.isfinite(value) and value > 0
                        for value in values.values()
                    ):
                        raise ValueError("OHLC values must be finite and positive")

                except (TypeError, ValueError, KeyError, OverflowError) as exc:
                    result["invalid_rows"] += 1
                    if len(result["errors"]) < MAX_EXAMPLES:
                        result["errors"].append(
                            f"Line {line_number}: invalid record: {exc}"
                        )
                    continue

                open_price = values["open"]
                high = values["high"]
                low = values["low"]
                close = values["close"]

                if high < max(open_price, low, close) or low > min(
                    open_price, high, close
                ):
                    result["invalid_ohlc_rows"] += 1
                    if len(result["errors"]) < MAX_EXAMPLES:
                        result["errors"].append(
                            f"Line {line_number}: inconsistent OHLC range"
                        )

                candle_month = datetime.fromtimestamp(
                    epoch, tz=timezone.utc
                ).strftime("%Y-%m")

                if candle_month != path.parent.name:
                    result["misplaced_month_rows"] += 1
                    if len(result["errors"]) < MAX_EXAMPLES:
                        result["errors"].append(
                            f"Line {line_number}: candle belongs in "
                            f"{candle_month}, not {path.parent.name}"
                        )

                if epoch in seen_in_file or epoch in seen_global:
                    result["duplicate_timestamps"] += 1
                    if len(result["errors"]) < MAX_EXAMPLES:
                        result["errors"].append(
                            f"Line {line_number}: duplicate epoch {epoch}"
                        )

                seen_in_file.add(epoch)
                seen_global.add(epoch)

                if previous_epoch is not None:
                    difference = epoch - previous_epoch

                    if difference <= 0:
                        result["non_increasing_timestamps"] += 1
                        if len(result["errors"]) < MAX_EXAMPLES:
                            result["errors"].append(
                                f"Line {line_number}: timestamp difference "
                                f"{difference} seconds"
                            )
                    else:
                        intervals[difference] += 1

                        if difference % GRANULARITY != 0:
                            result["irregular_intervals"] += 1
                            if len(result["errors"]) < MAX_EXAMPLES:
                                result["errors"].append(
                                    f"Line {line_number}: irregular interval "
                                    f"{difference} seconds"
                                )

                        elif difference > GRANULARITY:
                            missing = difference // GRANULARITY - 1
                            result["gap_count"] += 1
                            result["missing_minute_slots"] += missing

                            if len(result["gaps"]) < MAX_EXAMPLES:
                                result["gaps"].append({
                                    "previous_epoch": previous_epoch,
                                    "previous_utc": utc_iso(previous_epoch),
                                    "current_epoch": epoch,
                                    "current_utc": utc_iso(epoch),
                                    "interval_seconds": difference,
                                    "missing_one_minute_slots": missing,
                                })

                previous_epoch = epoch

                if result["first_epoch"] is None:
                    result["first_epoch"] = epoch

                result["last_epoch"] = epoch
                result["parsed_rows"] += 1

    except (OSError, csv.Error, UnicodeError) as exc:
        result["errors"].append(f"File read error: {exc}")

    if result["rows"] == 0:
        result["errors"].append("CSV contains a header but no candle rows")

    result["interval_frequency"] = {
        str(seconds): count
        for seconds, count in sorted(intervals.items())
    }

    return result


def main() -> int:
    REPORT_ROOT.mkdir(parents=True, exist_ok=True)

    files = (
        sorted(ARCHIVE_ROOT.glob("*/*.csv"))
        if ARCHIVE_ROOT.exists()
        else []
    )

    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "archive_root": str(ARCHIVE_ROOT),
        "granularity_seconds": GRANULARITY,
        "read_only": True,
        "gap_policy": (
            "Report missing slots; do not interpolate or modify archive data."
        ),
        "files_scanned": len(files),
        "symbols_scanned": 0,
        "total_rows": 0,
        "parsed_rows": 0,
        "invalid_rows": 0,
        "duplicate_timestamps": 0,
        "non_increasing_timestamps": 0,
        "invalid_ohlc_rows": 0,
        "misplaced_month_rows": 0,
        "irregular_intervals": 0,
        "gap_count": 0,
        "missing_minute_slots": 0,
        "file_results": [],
        "symbol_results": [],
        "status": "FAIL",
        "status_note": "",
    }

    if not files:
        report["status_note"] = "No monthly archive CSV files were found."

    else:
        global_seen = defaultdict(set)

        file_results = [
            audit_file(path, ARCHIVE_ROOT, global_seen)
            for path in files
        ]

        symbol_groups = defaultdict(list)

        for item in file_results:
            symbol_groups[item["symbol"]].append(item)

        report["file_results"] = file_results
        report["symbols_scanned"] = len(symbol_groups)

        for item in file_results:
            for key in (
                "rows",
                "parsed_rows",
                "invalid_rows",
                "duplicate_timestamps",
                "non_increasing_timestamps",
                "invalid_ohlc_rows",
                "misplaced_month_rows",
                "irregular_intervals",
                "gap_count",
                "missing_minute_slots",
            ):
                destination = "total_rows" if key == "rows" else key
                report[destination] += item[key]

        # Also inspect the boundary between consecutive monthly files.
        for symbol, items in sorted(symbol_groups.items()):
            items.sort(key=lambda item: item["file"])

            for previous_item, current_item in zip(items, items[1:]):
                previous_epoch = previous_item["last_epoch"]
                current_epoch = current_item["first_epoch"]

                if previous_epoch is None or current_epoch is None:
                    continue

                difference = current_epoch - previous_epoch

                if difference <= 0:
                    report["non_increasing_timestamps"] += 1

                elif difference % GRANULARITY != 0:
                    report["irregular_intervals"] += 1

                elif difference > GRANULARITY:
                    report["gap_count"] += 1
                    report["missing_minute_slots"] += (
                        difference // GRANULARITY - 1
                    )

            epochs = [
                epoch
                for item in items
                for epoch in (item["first_epoch"], item["last_epoch"])
                if epoch is not None
            ]

            report["symbol_results"].append({
                "symbol": symbol,
                "files": len(items),
                "rows": sum(item["rows"] for item in items),
                "parsed_rows": sum(item["parsed_rows"] for item in items),
                "invalid_rows": sum(item["invalid_rows"] for item in items),
                "duplicate_timestamps": sum(
                    item["duplicate_timestamps"] for item in items
                ),
                "non_increasing_timestamps": sum(
                    item["non_increasing_timestamps"] for item in items
                ),
                "invalid_ohlc_rows": sum(
                    item["invalid_ohlc_rows"] for item in items
                ),
                "misplaced_month_rows": sum(
                    item["misplaced_month_rows"] for item in items
                ),
                "irregular_intervals": sum(
                    item["irregular_intervals"] for item in items
                ),
                "gap_count": sum(item["gap_count"] for item in items),
                "missing_minute_slots": sum(
                    item["missing_minute_slots"] for item in items
                ),
                "first_epoch_observed": min(epochs) if epochs else None,
                "last_epoch_observed": max(epochs) if epochs else None,
            })

        hard_errors = sum(
            report[key]
            for key in (
                "invalid_rows",
                "duplicate_timestamps",
                "non_increasing_timestamps",
                "invalid_ohlc_rows",
                "misplaced_month_rows",
                "irregular_intervals",
            )
        )

        file_errors = sum(bool(item["errors"]) for item in file_results)

        if hard_errors or file_errors:
            report["status"] = "FAIL"
            report["status_note"] = (
                "One or more structural/data-integrity checks failed. "
                "Review file_results; no archive data was changed."
            )

        elif report["gap_count"]:
            report["status"] = "PASS_WITH_GAPS"
            report["status_note"] = (
                "Structural checks passed. Missing one-minute slots were "
                "detected and reported without being filled."
            )

        else:
            report["status"] = "PASS"
            report["status_note"] = (
                "All structural checks passed; no gaps detected."
            )

    json_path = REPORT_ROOT / "archive_integrity_latest.json"
    csv_path = REPORT_ROOT / "archive_integrity_symbols_latest.csv"

    json_path.write_text(
        json.dumps(report, indent=2),
        encoding="utf-8",
    )

    symbol_columns = [
        "symbol",
        "files",
        "rows",
        "parsed_rows",
        "invalid_rows",
        "duplicate_timestamps",
        "non_increasing_timestamps",
        "invalid_ohlc_rows",
        "misplaced_month_rows",
        "irregular_intervals",
        "gap_count",
        "missing_minute_slots",
        "first_epoch_observed",
        "last_epoch_observed",
    ]

    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=symbol_columns)
        writer.writeheader()
        writer.writerows(report["symbol_results"])

    print("========================================")
    print("D.A.T.E. ARCHIVE INTEGRITY AUDIT")
    print("========================================")

    for key in (
        "status",
        "files_scanned",
        "symbols_scanned",
        "total_rows",
        "parsed_rows",
        "invalid_rows",
        "duplicate_timestamps",
        "non_increasing_timestamps",
        "invalid_ohlc_rows",
        "misplaced_month_rows",
        "irregular_intervals",
        "gap_count",
        "missing_minute_slots",
    ):
        print(f"{key}: {report[key]}")

    print(report["status_note"])
    print(f"JSON report: {json_path}")
    print(f"Symbol CSV report: {csv_path}")

    return 1 if report["status"] == "FAIL" else 0


if __name__ == "__main__":
    sys.exit(main())
