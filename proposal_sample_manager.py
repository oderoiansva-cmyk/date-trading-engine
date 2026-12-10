
#!/usr/bin/env python3
"""
D.A.T.E. Phase 5D — Proposal Sample Manager.

Read-only research data manager.

Rules:
- Fewer than 30 observations per group: COLLECTION_ONLY.
- At least 30: chronological 70/30 split with boundary embargo.
- No proposal requests, authentication, profitability evaluation,
  or trading execution.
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
REPORT_ROOT = Path("reports/proposal_samples")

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

MINIMUM_GROUP_SAMPLES = 30
TRAIN_FRACTION = 0.70


def utc_now():
    return datetime.now(timezone.utc).isoformat()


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
        if number > 0 and str(number).strip() == str(value).strip():
            return number
    except (TypeError, ValueError, OverflowError):
        pass
    return None


def parse_utc(value):
    if not value:
        return None

    try:
        parsed = datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )

        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)

        return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return None


def load_quote_samples():
    files = sorted(QUOTE_ROOT.rglob("proposal_quotes_*.json"))

    if not files:
        raise FileNotFoundError(
            f"No timestamped proposal quote files found in {QUOTE_ROOT}"
        )

    samples = []
    seen = set()

    stats = {
        "source_files_found": len(files),
        "source_files_read": 0,
        "successful_quote_records_seen": 0,
        "valid_unique_samples": 0,
        "duplicate_observations_skipped": 0,
        "malformed_records_skipped": 0,
        "failed_quote_records_ignored": 0,
        "invalid_snapshot_files": 0,
    }

    for path in files:
        try:
            with path.open("r", encoding="utf-8") as handle:
                document = json.load(handle)
        except (OSError, json.JSONDecodeError) as exc:
            log(f"WARNING: Cannot read {path}: {exc}")
            stats["invalid_snapshot_files"] += 1
            continue

        if not isinstance(document, dict):
            stats["invalid_snapshot_files"] += 1
            continue

        records = document.get("quotes")

        if not isinstance(records, list):
            stats["invalid_snapshot_files"] += 1
            continue

        stats["source_files_read"] += 1

        for record in records:
            if not isinstance(record, dict):
                stats["malformed_records_skipped"] += 1
                continue

            if record.get("status") != "SUCCESS":
                stats["failed_quote_records_ignored"] += 1
                continue

            stats["successful_quote_records_seen"] += 1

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
            requested_at = parse_utc(
                record.get("requested_at_utc")
            )

            spot = safe_number(record.get("spot"))
            ask_price = safe_number(record.get("ask_price"))
            payout = safe_number(record.get("payout"))

            if (
                symbol not in EXPECTED_SYMBOLS
                or contract_type not in {"CALL", "PUT"}
                or duration is None
                or duration <= 0
                or not duration.is_integer()
                or duration_unit != "t"
                or spot_time is None
                or expiry is None
                or requested_at is None
                or spot is None
                or spot <= 0
                or ask_price is None
                or ask_price <= 0
                or payout is None
                or payout <= 0
            ):
                stats["malformed_records_skipped"] += 1
                continue

            duration = int(duration)

            key = (
                symbol,
                contract_type,
                duration,
                spot_time,
            )

            if key in seen:
                stats["duplicate_observations_skipped"] += 1
                continue

            seen.add(key)

            samples.append({
                "source_file": path.name,
                "symbol": symbol,
                "contract_type": contract_type,
                "duration": duration,
                "duration_unit": duration_unit,
                "currency": record.get("currency"),
                "stake_amount": safe_number(
                    record.get("stake_amount")
                ),
                "requested_at_utc": requested_at.isoformat(),
                "requested_at_epoch": int(
                    requested_at.timestamp()
                ),
                "proposal_spot": spot,
                "proposal_spot_time": spot_time,
                "date_expiry": expiry,
                "ask_price": ask_price,
                "payout": payout,
                "longcode": record.get("longcode"),
            })

    if not samples:
        raise ValueError(
            "No valid unique successful proposal observations found."
        )

    samples.sort(
        key=lambda row: (
            row["symbol"],
            row["contract_type"],
            row["duration"],
            row["requested_at_epoch"],
            row["proposal_spot_time"],
        )
    )

    stats["valid_unique_samples"] = len(samples)
    return samples, stats


def audit_tick_archive():
    files = sorted(TICK_ROOT.rglob("ticks_*.csv.gz"))

    if not files:
        raise FileNotFoundError(
            f"No compressed tick batches found in {TICK_ROOT}"
        )

    per_symbol = defaultdict(lambda: {
        "records": 0,
        "unique_timestamp_events": set(),
        "first_epoch": None,
        "last_epoch": None,
        "invalid_rows": 0,
    })

    stats = {
        "batch_files_found": len(files),
        "batch_files_read": 0,
        "valid_rows": 0,
        "invalid_rows": 0,
        "unknown_symbol_rows": 0,
        "exact_duplicate_rows": 0,
    }

    exact_rows = set()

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

                    if epoch is None or price is None or price <= 0:
                        stats["invalid_rows"] += 1
                        per_symbol[symbol]["invalid_rows"] += 1
                        continue

                    stats["valid_rows"] += 1

                    exact_key = (symbol, epoch, price)

                    if exact_key in exact_rows:
                        stats["exact_duplicate_rows"] += 1
                    else:
                        exact_rows.add(exact_key)

                    item = per_symbol[symbol]
                    item["records"] += 1
                    item["unique_timestamp_events"].add(epoch)

                    if (
                        item["first_epoch"] is None
                        or epoch < item["first_epoch"]
                    ):
                        item["first_epoch"] = epoch

                    if (
                        item["last_epoch"] is None
                        or epoch > item["last_epoch"]
                    ):
                        item["last_epoch"] = epoch

        except (
            OSError,
            EOFError,
            gzip.BadGzipFile,
            csv.Error,
        ) as exc:
            log(f"WARNING: Cannot read tick batch {path}: {exc}")

    coverage = {}

    for symbol in sorted(EXPECTED_SYMBOLS):
        item = per_symbol[symbol]
        first_epoch = item["first_epoch"]
        last_epoch = item["last_epoch"]

        elapsed_days = None

        if first_epoch is not None and last_epoch is not None:
            elapsed_days = round(
                (last_epoch - first_epoch) / 86400,
                6,
            )

        coverage[symbol] = {
            "records": item["records"],
            "unique_timestamp_events": len(
                item["unique_timestamp_events"]
            ),
            "first_tick_epoch": first_epoch,
            "last_tick_epoch": last_epoch,
            "elapsed_days": elapsed_days,
            "invalid_rows": item["invalid_rows"],
            "has_data": item["records"] > 0,
        }

    stats["symbols_with_data"] = sum(
        item["has_data"] for item in coverage.values()
    )
    stats["missing_symbols"] = [
        symbol for symbol, item in coverage.items()
        if not item["has_data"]
    ]

    return coverage, stats


def make_chronological_groups(samples):
    groups = defaultdict(list)

    for sample in samples:
        key = (
            sample["symbol"],
            sample["contract_type"],
            sample["duration"],
        )
        groups[key].append(sample)

    reports = []
    partitioned_samples = []

    for key in sorted(groups):
        symbol, contract_type, duration = key

        rows = sorted(
            groups[key],
            key=lambda row: (
                row["requested_at_epoch"],
                row["proposal_spot_time"],
            ),
        )

        count = len(rows)
        group_key = f"{symbol}|{contract_type}|{duration}t"
        embargo_seconds = duration * NOMINAL_INTERVAL[symbol]

        training = []
        testing = []
        purged = []

        if count < MINIMUM_GROUP_SAMPLES:
            # Do not create misleading train/test partitions.
            for row in rows:
                item = dict(row)
                item["sample_group"] = group_key
                item["partition"] = "COLLECTION_ONLY"
                partitioned_samples.append(item)

            research_status = "COLLECTION_ONLY"
            split_index = None
            test_start_epoch = None

        else:
            split_index = int(count * TRAIN_FRACTION)
            split_index = max(1, min(count - 1, split_index))

            test_start_epoch = rows[split_index][
                "requested_at_epoch"
            ]

            for index, row in enumerate(rows):
                item = dict(row)
                item["sample_group"] = group_key

                if index < split_index:
                    estimated_end = (
                        item["proposal_spot_time"] + embargo_seconds
                    )

                    if estimated_end >= test_start_epoch:
                        item["partition"] = (
                            "PURGED_BOUNDARY_EMBARGO"
                        )
                        purged.append(item)
                    else:
                        item["partition"] = "TRAIN"
                        training.append(item)
                else:
                    item["partition"] = "TEST"
                    testing.append(item)

                partitioned_samples.append(item)

            research_status = (
                "PARTITIONED_FOR_FURTHER_REVIEW"
            )

        first_time = rows[0]["requested_at_epoch"]
        last_time = rows[-1]["requested_at_epoch"]

        reports.append({
            "symbol": symbol,
            "contract_type": contract_type,
            "duration_ticks": duration,
            "total_unique_samples": count,
            "minimum_samples_required": MINIMUM_GROUP_SAMPLES,
            "training_samples": len(training),
            "testing_samples": len(testing),
            "purged_boundary_samples": len(purged),
            "collection_only_samples": (
                count if count < MINIMUM_GROUP_SAMPLES else 0
            ),
            "first_observation_utc": datetime.fromtimestamp(
                first_time, timezone.utc
            ).isoformat(),
            "last_observation_utc": datetime.fromtimestamp(
                last_time, timezone.utc
            ).isoformat(),
            "test_start_utc": (
                datetime.fromtimestamp(
                    test_start_epoch, timezone.utc
                ).isoformat()
                if test_start_epoch is not None else None
            ),
            "embargo_seconds": embargo_seconds,
            "chronological_split": split_index is not None,
            "group_key": group_key,
            "research_status": research_status,
        })

    return reports, partitioned_samples


def main():
    log("D.A.T.E. PHASE 5D — PROPOSAL SAMPLE MANAGER")
    log("Loading archived quote snapshots...")

    samples, quote_stats = load_quote_samples()

    log(f"Loaded {len(samples)} unique quote observations.")
    log("Auditing compressed tick archive...")

    tick_coverage, tick_stats = audit_tick_archive()

    log("Building sample groups and applying minimum sample gate...")

    group_reports, partitioned_samples = (
        make_chronological_groups(samples)
    )

    total_train = sum(
        row["training_samples"] for row in group_reports
    )
    total_test = sum(
        row["testing_samples"] for row in group_reports
    )
    total_purged = sum(
        row["purged_boundary_samples"] for row in group_reports
    )
    collection_only = sum(
        row["collection_only_samples"] for row in group_reports
    )

    collection_only_groups = sum(
        row["research_status"] == "COLLECTION_ONLY"
        for row in group_reports
    )

    partitioned_groups = sum(
        row["research_status"] == "PARTITIONED_FOR_FURTHER_REVIEW"
        for row in group_reports
    )

    summary = {
        "generated_at_utc": utc_now(),
        "phase": "5D — Proposal Sample Management",
        "read_only": True,
        "authenticated": False,
        "new_deriv_requests": 0,
        "buy_calls": 0,
        "sell_calls": 0,
        "trading_enabled": False,
        "execution_enabled": False,
        "profitability_evaluated": False,
        "quote_archive": quote_stats,
        "tick_archive": tick_stats,
        "unique_quote_observations": len(samples),
        "sample_groups": len(group_reports),
        "minimum_samples_required_per_group": MINIMUM_GROUP_SAMPLES,
        "training_fraction_target": TRAIN_FRACTION,
        "training_samples": total_train,
        "testing_samples": total_test,
        "purged_boundary_samples": total_purged,
        "collection_only_samples": collection_only,
        "collection_only_groups": collection_only_groups,
        "partitioned_groups": partitioned_groups,
        "chronological_partitioning": True,
        "boundary_embargo_enabled": True,
        "tick_archive_coverage_by_symbol": tick_coverage,
        "group_reports": group_reports,
        "methodology": (
            "Observations are deduplicated by symbol, contract type, "
            "duration and proposal spot timestamp. Groups with fewer "
            "than the configured minimum remain COLLECTION_ONLY; "
            "no training/testing split is created. Groups meeting the "
            "minimum are sorted chronologically and divided into earlier "
            "training and later testing observations. Training observations "
            "whose estimated duration window reaches the first testing "
            "observation are purged as a boundary embargo. This is a data "
            "organization gate, not strategy validation."
        ),
        "limitations": [
            "The 30-observation threshold is an operational minimum, "
            "not proof of statistical adequacy.",
            "Proposal spot is not a verified executed contract entry.",
            "Proposal proxy outcomes are not actual contract outcomes.",
            "The nominal tick cadence is an archive screening assumption.",
            "A clean archive does not prove every market tick was captured.",
            "Small samples must not be interpreted as statistical evidence.",
            "Chronological partitioning does not remove all market dependence.",
            "No strategy performance or profitability is established.",
        ],
    }

    REPORT_ROOT.mkdir(parents=True, exist_ok=True)

    json_path = REPORT_ROOT / "proposal_sample_manager_latest.json"
    groups_path = REPORT_ROOT / "proposal_sample_groups_latest.csv"
    samples_path = REPORT_ROOT / "proposal_samples_partitioned_latest.csv"

    with json_path.open("w", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=2, allow_nan=False)

    group_fields = [
        "symbol",
        "contract_type",
        "duration_ticks",
        "total_unique_samples",
        "minimum_samples_required",
        "training_samples",
        "testing_samples",
        "purged_boundary_samples",
        "collection_only_samples",
        "first_observation_utc",
        "last_observation_utc",
        "test_start_utc",
        "embargo_seconds",
        "chronological_split",
        "group_key",
        "research_status",
    ]

    with groups_path.open(
        "w", encoding="utf-8", newline=""
    ) as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=group_fields,
            extrasaction="ignore",
        )
        writer.writeheader()
        writer.writerows(group_reports)

    sample_fields = [
        "source_file",
        "symbol",
        "contract_type",
        "duration",
        "duration_unit",
        "currency",
        "stake_amount",
        "requested_at_utc",
        "proposal_spot",
        "proposal_spot_time",
        "date_expiry",
        "ask_price",
        "payout",
        "sample_group",
        "partition",
        "longcode",
    ]

    with samples_path.open(
        "w", encoding="utf-8", newline=""
    ) as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=sample_fields,
            extrasaction="ignore",
        )
        writer.writeheader()
        writer.writerows(partitioned_samples)

    log("============================================")
    log("PHASE 5D SAMPLE MANAGEMENT COMPLETE")
    log(json.dumps({
        "unique_quote_observations": len(samples),
        "sample_groups": len(group_reports),
        "minimum_samples_required_per_group": MINIMUM_GROUP_SAMPLES,
        "collection_only_groups": collection_only_groups,
        "partitioned_groups": partitioned_groups,
        "collection_only_samples": collection_only,
        "training_samples": total_train,
        "testing_samples": total_test,
        "purged_boundary_samples": total_purged,
        "tick_symbols_with_data": tick_stats["symbols_with_data"],
        "tick_invalid_rows": tick_stats["invalid_rows"],
        "quote_duplicates_skipped": (
            quote_stats["duplicate_observations_skipped"]
        ),
        "profitability_evaluated": False,
        "trading_enabled": False,
        "execution_enabled": False,
    }, indent=2))
    log("Reports saved to reports/proposal_samples/")

    if not group_reports:
        raise SystemExit("No sample groups were generated.")

    if tick_stats["symbols_with_data"] == 0:
        raise SystemExit("No valid tick archive data was found.")


if __name__ == "__main__":
    main()
