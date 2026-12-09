
#!/usr/bin/env python3
"""Reproducible, read-only dataset preparation for D.A.T.E."""

from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ARCHIVE_ROOT = Path(os.getenv("DATE_ARCHIVE_ROOT", "data"))
OUTPUT_ROOT = Path(os.getenv("DATE_PREPARED_ROOT", "prepared"))

GRANULARITY = 60
EXPECTED_COLUMNS = ["epoch", "open", "high", "low", "close"]

MIN_INTRADAY_DAYS = 60
MIN_COMPLETE_DAYS = 30
MIN_COVERAGE = 98.0
MAX_UNEXPLAINED_GAP_SECONDS = 900

MIN_SCALPING_TICK_DAYS = 30


def utc_datetime(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc)


def utc_iso(epoch):
    return utc_datetime(epoch).isoformat()


def sha256_file(path):
    digest = hashlib.sha256()

    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)

    return digest.hexdigest()


def safe_filename(symbol):
    value = re.sub(r"[^A-Za-z0-9_-]", "_", symbol)

    if not value:
        raise ValueError("Invalid instrument symbol.")

    return value


def load_symbol(symbol, paths):
    records = []
    errors = []
    source_files = []
    archive_order = []

    for path in sorted(paths):
        source_files.append({
            "path": str(path),
            "sha256": sha256_file(path)
        })

        try:
            with path.open(
                "r", encoding="utf-8-sig", newline=""
            ) as handle:
                reader = csv.DictReader(handle)

                if reader.fieldnames != EXPECTED_COLUMNS:
                    errors.append({
                        "file": str(path),
                        "error": "CSV header mismatch"
                    })
                    continue

                for line_number, row in enumerate(reader, start=2):
                    try:
                        epoch = int(row["epoch"])

                        raw = {
                            key: row[key]
                            for key in (
                                "open", "high", "low", "close"
                            )
                        }

                        values = {
                            key: float(value)
                            for key, value in raw.items()
                        }

                        if epoch <= 0:
                            raise ValueError("Invalid epoch")

                        if epoch % GRANULARITY != 0:
                            raise ValueError(
                                "Candle epoch is not minute-aligned"
                            )

                        if not all(
                            math.isfinite(value) and value > 0
                            for value in values.values()
                        ):
                            raise ValueError(
                                "OHLC values must be finite and positive"
                            )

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
                            raise ValueError(
                                "Invalid OHLC relationship"
                            )

                        actual_month = utc_datetime(
                            epoch
                        ).strftime("%Y-%m")

                        if actual_month != path.parent.name:
                            raise ValueError(
                                "Incorrect monthly archive placement"
                            )

                        records.append({
                            "epoch": epoch,
                            **raw
                        })

                        archive_order.append(epoch)

                    except (
                        ValueError,
                        TypeError,
                        KeyError,
                        OverflowError
                    ) as exc:
                        errors.append({
                            "file": str(path),
                            "line": line_number,
                            "error": str(exc)
                        })

        except (OSError, csv.Error, UnicodeError) as exc:
            errors.append({
                "file": str(path),
                "error": str(exc)
            })

    duplicate_count = (
        len(archive_order) - len(set(archive_order))
    )

    out_of_order_count = sum(
        current < previous
        for previous, current in zip(
            archive_order, archive_order[1:]
        )
    )

    records.sort(key=lambda item: item["epoch"])

    unique_records = []
    seen = set()

    for record in records:
        epoch = record["epoch"]

        if epoch in seen:
            continue

        seen.add(epoch)
        unique_records.append(record)

    irregular_intervals = 0
    missing_slots = 0
    gap_events = []
    intervals = []

    for previous, current in zip(
        unique_records, unique_records[1:]
    ):
        difference = current["epoch"] - previous["epoch"]
        intervals.append(difference)

        if difference <= 0 or difference % GRANULARITY != 0:
            irregular_intervals += 1

        elif difference > GRANULARITY:
            missing = difference // GRANULARITY - 1
            missing_slots += missing

            gap_events.append({
                "previous_utc": utc_iso(previous["epoch"]),
                "current_utc": utc_iso(current["epoch"]),
                "interval_seconds": difference,
                "missing_minute_slots": missing
            })

    if unique_records:
        first_epoch = unique_records[0]["epoch"]
        last_epoch = unique_records[-1]["epoch"]
        span_seconds = last_epoch - first_epoch
        span_days = span_seconds / 86400

        expected_slots = (
            span_seconds // GRANULARITY + 1
            if span_seconds % GRANULARITY == 0
            else None
        )

        coverage = (
            len(unique_records) / expected_slots * 100
            if expected_slots else None
        )

        daily_epochs = defaultdict(set)

        for record in unique_records:
            epoch = record["epoch"]
            day = utc_datetime(epoch).date().isoformat()
            daily_epochs[day].add(epoch)

        complete_days = []

        for day, epochs in sorted(daily_epochs.items()):
            day_start = int(
                datetime.strptime(
                    day, "%Y-%m-%d"
                ).replace(tzinfo=timezone.utc).timestamp()
            )

            if (
                len(epochs) == 1440
                and min(epochs) == day_start
                and max(epochs) == day_start + 1439 * 60
            ):
                complete_days.append(day)

        longest_gap = max(intervals, default=0)

    else:
        first_epoch = None
        last_epoch = None
        span_days = 0
        expected_slots = None
        coverage = None
        complete_days = []
        longest_gap = 0

    structural_failures = (
        bool(errors)
        or duplicate_count > 0
        or out_of_order_count > 0
        or irregular_intervals > 0
    )

    return {
        "symbol": symbol,
        "records": unique_records,
        "source_files": source_files,
        "source_rows": len(archive_order),
        "unique_candles": len(unique_records),
        "first_epoch": first_epoch,
        "last_epoch": last_epoch,
        "first_utc": utc_iso(first_epoch) if first_epoch else None,
        "last_utc": utc_iso(last_epoch) if last_epoch else None,
        "span_days": round(span_days, 4),
        "expected_minute_slots": expected_slots,
        "coverage_percentage": (
            round(coverage, 4) if coverage is not None else None
        ),
        "missing_minute_slots": missing_slots,
        "complete_utc_days": complete_days,
        "complete_utc_day_count": len(complete_days),
        "longest_interval_seconds": longest_gap,
        "gap_event_count": len(gap_events),
        "gap_examples": gap_events[:100],
        "duplicate_timestamps": duplicate_count,
        "out_of_order_timestamps": out_of_order_count,
        "irregular_intervals": irregular_intervals,
        "validation_errors": errors[:100],
        "structural_failures": structural_failures
    }


def qualify_intraday(item):
    reasons = []

    if item["structural_failures"]:
        reasons.append("Structural integrity failure")

    if item["span_days"] < MIN_INTRADAY_DAYS:
        reasons.append(
            f"Historical depth below {MIN_INTRADAY_DAYS} days"
        )

    coverage = item["coverage_percentage"]

    if coverage is None or coverage < MIN_COVERAGE:
        reasons.append(
            f"Coverage below {MIN_COVERAGE}% or unavailable"
        )

    if item["complete_utc_day_count"] < MIN_COMPLETE_DAYS:
        reasons.append(
            f"Fewer than {MIN_COMPLETE_DAYS} complete UTC days"
        )

    if (
        item["longest_interval_seconds"]
        > MAX_UNEXPLAINED_GAP_SECONDS
    ):
        reasons.append(
            "Unexplained gap exceeds 15 minutes"
        )

    status = "QUALIFIED" if not reasons else "NOT_QUALIFIED"

    return {
        "status": status,
        "reasons": reasons
    }


def qualify_scalping(item):
    # This project currently has no qualified historical tick archive.
    return {
        "status": "NOT_QUALIFIED",
        "reasons": [
            "Historical tick dataset not available",
            f"Minimum required tick history: "
            f"{MIN_SCALPING_TICK_DAYS} calendar days",
            "One-minute candles cannot substitute for tick history"
        ]
    }


def write_prepared_csv(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)

    with path.open(
        "w", encoding="utf-8", newline=""
    ) as handle:
        writer = csv.DictWriter(
            handle, fieldnames=EXPECTED_COLUMNS
        )

        writer.writeheader()
        writer.writerows(records)


def main():
    files = (
        sorted(ARCHIVE_ROOT.glob("*/*.csv"))
        if ARCHIVE_ROOT.exists()
        else []
    )

    grouped = defaultdict(list)

    for path in files:
        grouped[path.stem].append(path)

    if not grouped:
        raise SystemExit(
            "No monthly archive CSV files were found."
        )

    results = [
        load_symbol(symbol, paths)
        for symbol, paths in sorted(grouped.items())
    ]

    # Deterministic snapshot ID from the source-file content hashes.
    identity = hashlib.sha256()

    for item in results:
        for source in item["source_files"]:
            identity.update(source["path"].encode("utf-8"))
            identity.update(source["sha256"].encode("ascii"))

    snapshot_id = "candles-" + identity.hexdigest()[:16]

    snapshot_root = OUTPUT_ROOT / snapshot_id
    candle_root = snapshot_root / "candles"

    manifest_symbols = []
    qualification_rows = []

    prepared_count = 0
    rejected_count = 0

    for item in results:
        intraday = qualify_intraday(item)
        scalping = qualify_scalping(item)

        prepared_path = None
        prepared_sha256 = None

        if not item["structural_failures"] and item["records"]:
            prepared_path = (
                candle_root / f"{safe_filename(item['symbol'])}.csv"
            )

            write_prepared_csv(
                prepared_path, item["records"]
            )

            prepared_sha256 = sha256_file(prepared_path)
            prepared_count += 1

        else:
            rejected_count += 1

        manifest_symbols.append({
            key: value
            for key, value in item.items()
            if key != "records"
        } | {
            "intraday_qualification": intraday,
            "scalping_qualification": scalping,
            "prepared_file": (
                str(prepared_path.relative_to(snapshot_root))
                if prepared_path else None
            ),
            "prepared_sha256": prepared_sha256
        })

        qualification_rows.append({
            "symbol": item["symbol"],
            "intraday_status": intraday["status"],
            "intraday_reasons": "; ".join(intraday["reasons"]),
            "scalping_status": scalping["status"],
            "scalping_reasons": "; ".join(scalping["reasons"]),
            "span_days": item["span_days"],
            "coverage_percentage": item["coverage_percentage"],
            "complete_utc_day_count": item["complete_utc_day_count"],
            "missing_minute_slots": item["missing_minute_slots"],
            "longest_interval_seconds": item["longest_interval_seconds"],
            "structural_failures": item["structural_failures"]
        })

    manifest = {
        "engine": "D.A.T.E. Reproducible Dataset Preparation",
        "snapshot_id": snapshot_id,
        "generated_at_utc": datetime.now(
            timezone.utc
        ).isoformat(),
        "source_archive": str(ARCHIVE_ROOT),
        "source_archive_modified": False,
        "source_data_authenticated": False,
        "trading_enabled": False,
        "policy_version": "1.0",
        "preparation_method": (
            "Validate, sort chronologically, remove duplicate copies "
            "only after recording duplicate failures, and preserve "
            "original valid OHLC text values."
        ),
        "qualification_thresholds": {
            "intraday_minimum_days": MIN_INTRADAY_DAYS,
            "intraday_minimum_coverage_percent": MIN_COVERAGE,
            "intraday_minimum_complete_utc_days": MIN_COMPLETE_DAYS,
            "intraday_maximum_unexplained_gap_seconds":
                MAX_UNEXPLAINED_GAP_SECONDS,
            "scalping_minimum_tick_days": MIN_SCALPING_TICK_DAYS
        },
        "symbols_scanned": len(results),
        "prepared_symbols": prepared_count,
        "symbols_rejected_for_structural_failures": rejected_count,
        "symbols_qualified_intraday": sum(
            row["intraday_status"] == "QUALIFIED"
            for row in qualification_rows
        ),
        "symbols_qualified_scalping": sum(
            row["scalping_status"] == "QUALIFIED"
            for row in qualification_rows
        ),
        "symbols": manifest_symbols
    }

    snapshot_root.mkdir(parents=True, exist_ok=True)

    (snapshot_root / "manifest.json").write_text(
        json.dumps(manifest, indent=2),
        encoding="utf-8"
    )

    qualification_path = (
        snapshot_root / "qualification_report.csv"
    )

    with qualification_path.open(
        "w", encoding="utf-8", newline=""
    ) as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=list(qualification_rows[0].keys())
        )
        writer.writeheader()
        writer.writerows(qualification_rows)

    print("========================================")
    print("D.A.T.E. DATASET PREPARATION")
    print("========================================")
    print(f"Snapshot: {snapshot_id}")
    print(f"Symbols scanned: {len(results)}")
    print(f"Prepared snapshots: {prepared_count}")
    print(f"Structural rejections: {rejected_count}")
    print(
        "Intraday qualified: "
        f"{manifest['symbols_qualified_intraday']}"
    )
    print(
        "Scalping qualified: "
        f"{manifest['symbols_qualified_scalping']}"
    )
    print(f"Output: {snapshot_root}")
    print("Source archive modified: False")
    print("Authenticated: False")
    print("Trading enabled: False")


if __name__ == "__main__":
    main()
