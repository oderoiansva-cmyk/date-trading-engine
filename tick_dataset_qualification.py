
#!/usr/bin/env python3
"""D.A.T.E. - Tick Dataset Qualification Gate.

Combines the tick coverage and integrity audit reports.
Read-only: does not modify archived data or execute trades.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

REPORT_DIR = Path("reports")

COVERAGE_FILE = REPORT_DIR / "tick_dataset_coverage_latest.json"
INTEGRITY_FILE = REPORT_DIR / "tick_archive_integrity_latest.json"
OUTPUT_FILE = REPORT_DIR / "tick_dataset_qualification_latest.json"
CSV_FILE = REPORT_DIR / "tick_dataset_qualification_symbols_latest.csv"

MINIMUM_DAYS = 30
PREFERRED_DAYS = 90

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


def load_json(path: Path) -> dict:
    if not path.exists():
        raise FileNotFoundError(f"Required report missing: {path}")

    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)

    if not isinstance(data, dict):
        raise ValueError(f"Report must contain a JSON object: {path}")

    return data


def index_by_symbol(items: list, source_name: str) -> dict:
    if not isinstance(items, list):
        raise ValueError(f"{source_name} symbol results must be a list")

    indexed = {}

    for item in items:
        if not isinstance(item, dict):
            raise ValueError(f"Invalid symbol record in {source_name}")

        symbol = item.get("symbol")

        if not isinstance(symbol, str) or not symbol:
            raise ValueError(f"Missing symbol in {source_name}")

        if symbol in indexed:
            raise ValueError(
                f"Duplicate symbol {symbol} in {source_name}"
            )

        indexed[symbol] = item

    return indexed


def qualify_symbol(coverage: dict, integrity: dict, global_integrity_ok: bool):
    reasons = []
    warnings = []

    records = int(coverage.get("records") or 0)
    elapsed_days = float(coverage.get("elapsed_span_days") or 0)
    estimated_gaps = int(
        coverage.get("estimated_missing_tick_slots") or 0
    )

    integrity_errors = integrity.get("errors") or []
    irregular_intervals = int(
        integrity.get("irregular_interval_count") or 0
    )
    exact_duplicates = int(
        integrity.get("exact_duplicate_records") or 0
    )
    state_matches = integrity.get("state_matches_archive")

    if records <= 0:
        reasons.append("No valid tick records available.")

    if elapsed_days < MINIMUM_DAYS:
        reasons.append(
            f"Historical depth below {MINIMUM_DAYS} days."
        )

    if not global_integrity_ok:
        reasons.append("Global archive integrity gate failed.")

    if integrity_errors:
        reasons.append("Instrument-level integrity errors detected.")

    if irregular_intervals > 0:
        reasons.append("Irregular tick intervals detected.")

    if exact_duplicates > 0:
        reasons.append("Exact duplicate tick records detected.")

    if state_matches is not True:
        reasons.append("Archive state does not match latest archived tick.")

    if estimated_gaps > 0:
        warnings.append(
            f"{estimated_gaps} estimated missing tick slots; "
            "these are cadence-based estimates, not confirmed missed ticks."
        )

    if integrity.get("gap_count", 0) > 0:
        warnings.append(
            "Observed tick gaps must remain disclosed in research."
        )

    if elapsed_days >= PREFERRED_DAYS:
        history_depth = "PREFERRED_90_DAY_DEPTH"
    elif elapsed_days >= MINIMUM_DAYS:
        history_depth = "MINIMUM_30_DAY_DEPTH_MET"
    else:
        history_depth = "BELOW_MINIMUM"

    hard_failure = bool(reasons)

    if hard_failure:
        status = "NOT_QUALIFIED"
    elif warnings:
        status = "CONDITIONALLY_QUALIFIED"
    else:
        status = "QUALIFIED"

    return {
        "symbol": coverage["symbol"],
        "records": records,
        "elapsed_span_days": round(elapsed_days, 4),
        "history_depth": history_depth,
        "integrity_errors": len(integrity_errors),
        "irregular_intervals": irregular_intervals,
        "gap_intervals": int(integrity.get("gap_count") or 0),
        "estimated_missing_tick_slots": estimated_gaps,
        "state_matches_archive": state_matches,
        "qualification_status": status,
        "eligible_for_exploratory_scalping_research": (
            status in ("QUALIFIED", "CONDITIONALLY_QUALIFIED")
        ),
        "reasons": reasons,
        "warnings": warnings,
    }


def main() -> int:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)

    coverage_report = load_json(COVERAGE_FILE)
    integrity_report = load_json(INTEGRITY_FILE)

    coverage_items = index_by_symbol(
        coverage_report.get("symbols", []),
        "coverage report",
    )

    integrity_items = index_by_symbol(
        integrity_report.get("symbol_results", []),
        "integrity report",
    )

    global_integrity_ok = (
        integrity_report.get("status") in ("PASS", "PASS_WITH_GAPS")
        and int(integrity_report.get("invalid_rows") or 0) == 0
        and int(integrity_report.get("unknown_symbols") or 0) == 0
        and int(integrity_report.get("exact_duplicate_records") or 0) == 0
        and int(integrity_report.get("non_chronological_rows") or 0) == 0
        and int(integrity_report.get("misplaced_batches") or 0) == 0
        and not integrity_report.get("state_errors")
        and not integrity_report.get("missing_expected_symbols")
    )

    results = []

    for symbol in EXPECTED_SYMBOLS:
        coverage = coverage_items.get(symbol)
        integrity = integrity_items.get(symbol)

        if coverage is None or integrity is None:
            results.append({
                "symbol": symbol,
                "records": 0,
                "elapsed_span_days": 0,
                "history_depth": "BELOW_MINIMUM",
                "integrity_errors": 1,
                "irregular_intervals": 0,
                "gap_intervals": 0,
                "estimated_missing_tick_slots": 0,
                "state_matches_archive": None,
                "qualification_status": "NOT_QUALIFIED",
                "eligible_for_exploratory_scalping_research": False,
                "reasons": ["Missing coverage or integrity result."],
                "warnings": [],
            })
            continue

        results.append(
            qualify_symbol(
                coverage,
                integrity,
                global_integrity_ok,
            )
        )

    qualified = sum(
        item["qualification_status"] == "QUALIFIED"
        for item in results
    )

    conditional = sum(
        item["qualification_status"] == "CONDITIONALLY_QUALIFIED"
        for item in results
    )

    not_qualified = sum(
        item["qualification_status"] == "NOT_QUALIFIED"
        for item in results
    )

    report = {
        "project": "D.A.T.E.",
        "report": "Tick Dataset Qualification",
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "read_only": True,
        "authenticated": False,
        "trading_enabled": False,
        "global_integrity_gate": (
            "PASS" if global_integrity_ok else "FAIL"
        ),
        "policy": {
            "minimum_scalping_history_days": MINIMUM_DAYS,
            "preferred_scalping_history_days": PREFERRED_DAYS,
            "qualification_is_instrument_specific": True,
            "qualification_does_not_prove_profitability": True,
        },
        "summary": {
            "expected_instruments": len(EXPECTED_SYMBOLS),
            "qualified": qualified,
            "conditionally_qualified": conditional,
            "not_qualified": not_qualified,
            "exploratory_research_eligible": qualified + conditional,
        },
        "important_limitations": [
            "History depth alone does not establish a trading edge.",
            "Conditional qualification requires review of disclosed warnings.",
            "Estimated missing ticks are not proof of missed generated ticks.",
            "Passing this gate does not authorize trading.",
            "Deriv Options payouts, execution costs, latency and slippage "
            "are not evaluated by this report.",
        ],
        "symbols": results,
    }

    OUTPUT_FILE.write_text(
        json.dumps(report, indent=2, allow_nan=False),
        encoding="utf-8",
    )

    columns = [
        "symbol",
        "records",
        "elapsed_span_days",
        "history_depth",
        "integrity_errors",
        "irregular_intervals",
        "gap_intervals",
        "estimated_missing_tick_slots",
        "state_matches_archive",
        "qualification_status",
        "eligible_for_exploratory_scalping_research",
    ]

    import csv

    with CSV_FILE.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()

        for item in results:
            writer.writerow({
                key: item.get(key)
                for key in columns
            })

    print("D.A.T.E. - TICK DATASET QUALIFICATION")
    print(f"Global integrity gate: {report['global_integrity_gate']}")
    print(f"Qualified: {qualified}")
    print(f"Conditionally qualified: {conditional}")
    print(f"Not qualified: {not_qualified}")

    for item in results:
        print(
            f"{item['symbol']}: "
            f"{item['elapsed_span_days']:.2f} days | "
            f"{item['qualification_status']}"
        )

    print(f"JSON report: {OUTPUT_FILE}")
    print(f"CSV report: {CSV_FILE}")

    if len(coverage_items) != len(EXPECTED_SYMBOLS):
        return 1

    if len(integrity_items) != len(EXPECTED_SYMBOLS):
        return 1

    if not global_integrity_ok:
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
