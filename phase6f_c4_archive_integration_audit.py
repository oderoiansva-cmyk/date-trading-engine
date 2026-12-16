#!/usr/bin/env python3
"""D.A.T.E. Phase 6F-C.4 — read-only archive integration readiness audit.

Compares the three Phase 6F-C candidate files with the immutable research-data
checkout. Produces a proposed integration manifest only. Never writes to archive.
"""
import csv
import hashlib
import json
import math
import subprocess
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ARCHIVE_ROOT = Path("../archive/data")
PILOT_ROOT = Path("reports/phase6f_c")
C3_REPORT = Path("reports/phase6f_c3/phase6f_c3_validation_report.json")
OUT = Path("reports/phase6f_c4")
SYMBOLS = ["1HZ100V", "R_100", "WLDAUD"]
EXPECTED_ARCHIVE_HEADER = ["epoch", "open", "high", "low", "close"]
EXPECTED_CANDIDATE_HEADER = ["symbol", "epoch", "open", "high", "low", "close"]
STEP = 60
MAX_EXAMPLES = 100


def utc_iso(epoch):
    return datetime.fromtimestamp(int(epoch), timezone.utc).isoformat()


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def git_revision(path):
    try:
        return subprocess.check_output(
            ["git", "-C", str(path), "rev-parse", "HEAD"],
            text=True, stderr=subprocess.STDOUT
        ).strip()
    except Exception as exc:
        return f"UNAVAILABLE: {exc}"


def parse_ohlc(row, keys):
    values = {key: float(row[key]) for key in keys}
    if not all(math.isfinite(v) and v > 0 for v in values.values()):
        raise ValueError("OHLC values must be finite and positive")
    if values["high"] < max(values["open"], values["close"], values["low"]):
        raise ValueError("high is below another OHLC value")
    if values["low"] > min(values["open"], values["close"], values["high"]):
        raise ValueError("low is above another OHLC value")
    return values


def load_candidates():
    result = {}
    for symbol in SYMBOLS:
        path = PILOT_ROOT / "staging" / f"{symbol}_M1_candidate.csv"
        if not path.exists():
            raise FileNotFoundError(f"Missing candidate file: {path}")
        rows = []
        errors = []
        with path.open("r", newline="", encoding="utf-8-sig") as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames != EXPECTED_CANDIDATE_HEADER:
                raise ValueError(
                    f"{path}: expected header {EXPECTED_CANDIDATE_HEADER}, got {reader.fieldnames}"
                )
            for line, row in enumerate(reader, start=2):
                try:
                    if row["symbol"] != symbol:
                        raise ValueError(f"wrong symbol value {row['symbol']!r}")
                    epoch = int(float(row["epoch"]))
                    if epoch <= 0 or epoch % STEP:
                        raise ValueError(f"invalid M1 epoch {epoch}")
                    prices = parse_ohlc(row, ("open", "high", "low", "close"))
                    rows.append({"epoch": epoch, **prices})
                except Exception as exc:
                    errors.append({"line": line, "error": str(exc)})
        epochs = [r["epoch"] for r in rows]
        counts = Counter(epochs)
        duplicates = sum(n - 1 for n in counts.values() if n > 1)
        out_of_order = sum(1 for a, b in zip(epochs, epochs[1:]) if b <= a)
        result[symbol] = {
            "path": str(path),
            "rows": rows,
            "epochs": set(epochs),
            "invalid_rows": errors,
            "duplicate_rows": duplicates,
            "non_increasing_steps": out_of_order,
            "first_epoch": min(epochs) if epochs else None,
            "last_epoch": max(epochs) if epochs else None,
        }
    return result


def audit_archive():
    if not ARCHIVE_ROOT.exists():
        raise FileNotFoundError(f"Archive root not found: {ARCHIVE_ROOT}")
    files = sorted(ARCHIVE_ROOT.glob("*/*.csv"))
    if not files:
        raise FileNotFoundError("No monthly archive CSV files found")

    target_epochs = {symbol: set() for symbol in SYMBOLS}
    target_counts = {symbol: Counter() for symbol in SYMBOLS}
    target_rows = {symbol: 0 for symbol in SYMBOLS}
    target_invalid = {symbol: [] for symbol in SYMBOLS}
    target_order_errors = {symbol: [] for symbol in SYMBOLS}
    target_month_errors = {symbol: [] for symbol in SYMBOLS}
    file_summaries = []
    all_archive_hashes = {}
    archive_head = git_revision(ARCHIVE_ROOT.parent)

    for path in files:
        symbol = path.stem
        if symbol not in SYMBOLS:
            continue
        relative = str(path.relative_to(ARCHIVE_ROOT))
        all_archive_hashes[relative] = sha256_file(path)
        previous = None
        file_epochs = []
        with path.open("r", newline="", encoding="utf-8-sig") as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames != EXPECTED_ARCHIVE_HEADER:
                target_invalid[symbol].append({
                    "file": relative,
                    "error": f"header mismatch: {reader.fieldnames}"
                })
                file_summaries.append({
                    "file": relative, "symbol": symbol, "rows": 0,
                    "header_valid": False
                })
                continue
            for line, row in enumerate(reader, start=2):
                target_rows[symbol] += 1
                try:
                    epoch = int(float(row["epoch"]))
                    if epoch <= 0 or epoch % STEP:
                        raise ValueError(f"invalid M1 epoch {epoch}")
                    parse_ohlc(row, ("open", "high", "low", "close"))
                    candle_month = datetime.fromtimestamp(
                        epoch, timezone.utc
                    ).strftime("%Y-%m")
                    if candle_month != path.parent.name:
                        if len(target_month_errors[symbol]) < MAX_EXAMPLES:
                            target_month_errors[symbol].append({
                                "file": relative, "line": line,
                                "epoch": epoch, "actual_month": candle_month
                            })
                    if previous is not None and epoch <= previous:
                        if len(target_order_errors[symbol]) < MAX_EXAMPLES:
                            target_order_errors[symbol].append({
                                "file": relative, "line": line,
                                "previous_epoch": previous, "epoch": epoch
                            })
                    previous = epoch
                    file_epochs.append(epoch)
                    target_epochs[symbol].add(epoch)
                    target_counts[symbol][epoch] += 1
                except Exception as exc:
                    if len(target_invalid[symbol]) < MAX_EXAMPLES:
                        target_invalid[symbol].append({
                            "file": relative, "line": line, "error": str(exc)
                        })
        file_summaries.append({
            "file": relative, "symbol": symbol, "rows": len(file_epochs),
            "header_valid": True,
            "first_epoch": min(file_epochs) if file_epochs else None,
            "last_epoch": max(file_epochs) if file_epochs else None,
        })

    # Check ordering and overlap across monthly files in chronological file order.
    cross_file_errors = {symbol: [] for symbol in SYMBOLS}
    for symbol in SYMBOLS:
        summaries = sorted(
            [x for x in file_summaries if x["symbol"] == symbol],
            key=lambda x: x["file"]
        )
        for left, right in zip(summaries, summaries[1:]):
            if left.get("last_epoch") is not None and right.get("first_epoch") is not None:
                if right["first_epoch"] <= left["last_epoch"]:
                    cross_file_errors[symbol].append({
                        "previous_file": left["file"],
                        "next_file": right["file"],
                        "previous_last_epoch": left["last_epoch"],
                        "next_first_epoch": right["first_epoch"]
                    })

    return {
        "archive_head": archive_head,
        "files": file_summaries,
        "hashes": all_archive_hashes,
        "epochs": target_epochs,
        "counts": target_counts,
        "rows": target_rows,
        "invalid": target_invalid,
        "order_errors": target_order_errors,
        "month_errors": target_month_errors,
        "cross_file_errors": cross_file_errors,
    }


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    if not C3_REPORT.exists():
        raise FileNotFoundError(f"Missing prerequisite C.3 report: {C3_REPORT}")
    c3 = json.loads(C3_REPORT.read_text(encoding="utf-8"))
    c3_symbols = {item.get("symbol"): item for item in c3.get("symbols", [])}
    c3_pass = (
        c3.get("summary", {}).get("symbols_passed") == len(SYMBOLS)
        and c3.get("summary", {}).get("symbols_requiring_review") == 0
        and all(c3_symbols.get(s, {}).get("status") == "PASS" for s in SYMBOLS)
        and c3.get("safety", {}).get("archive_merge_approved") is False
    )
    if not c3_pass:
        raise RuntimeError("C.3 prerequisite is not a clean 3/3 PASS; C.4 will not proceed")

    candidates = load_candidates()
    archive = audit_archive()
    symbol_reports = []
    manifest_rows = []
    all_pass = True

    for symbol in SYMBOLS:
        candidate = candidates[symbol]
        archive_epochs = archive["epochs"][symbol]
        candidate_epochs = candidate["epochs"]
        collisions = sorted(candidate_epochs & archive_epochs)
        candidate_counts = Counter(r["epoch"] for r in candidate["rows"])
        archive_counts = archive["counts"][symbol]
        duplicate_archive_epochs = sorted(
            epoch for epoch, count in archive_counts.items() if count > 1
        )
        candidate_first = candidate["first_epoch"]
        candidate_last = candidate["last_epoch"]
        archive_first = min(archive_epochs) if archive_epochs else None
        archive_last = max(archive_epochs) if archive_epochs else None

        boundary = {
            "candidate_first_utc": utc_iso(candidate_first) if candidate_first else None,
            "candidate_last_utc": utc_iso(candidate_last) if candidate_last else None,
            "archive_first_utc": utc_iso(archive_first) if archive_first else None,
            "archive_last_utc": utc_iso(archive_last) if archive_last else None,
            "candidate_precedes_archive": (
                candidate_last is not None and archive_first is not None
                and candidate_last < archive_first
            ),
            "exact_one_minute_join": (
                candidate_last is not None and archive_first is not None
                and archive_first - candidate_last == STEP
            ),
            "candidate_archive_boundary_seconds": (
                archive_first - candidate_last
                if candidate_last is not None and archive_first is not None else None
            )
        }
        checks = {
            "c3_validation_pass": True,
            "candidate_invalid_rows_zero": len(candidate["invalid_rows"]) == 0,
            "candidate_duplicate_rows_zero": candidate["duplicate_rows"] == 0,
            "candidate_ordering_strict": candidate["non_increasing_steps"] == 0,
            "archive_rows_present": archive["rows"][symbol] > 0,
            "archive_invalid_rows_zero": len(archive["invalid"][symbol]) == 0,
            "archive_duplicate_timestamps_zero": len(duplicate_archive_epochs) == 0,
            "archive_file_ordering_valid": len(archive["order_errors"][symbol]) == 0,
            "archive_month_placement_valid": len(archive["month_errors"][symbol]) == 0,
            "archive_cross_file_ordering_valid": len(archive["cross_file_errors"][symbol]) == 0,
            "candidate_archive_timestamp_collisions_zero": len(collisions) == 0,
            "candidate_precedes_archive": boundary["candidate_precedes_archive"],
            "exact_one_minute_join": boundary["exact_one_minute_join"],
        }
        passed = all(checks.values())
        all_pass = all_pass and passed

        # Produce a deterministic month-by-month insertion manifest, not merged data.
        by_month = defaultdict(int)
        for epoch in candidate_epochs:
            month = datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m")
            by_month[month] += 1
        for month, rows in sorted(by_month.items()):
            manifest_rows.append({
                "symbol": symbol,
                "month": month,
                "candidate_rows_to_consider": rows,
                "target_archive_path": f"data/{month}/{symbol}.csv",
                "action": "PROPOSED_APPEND_AND_SORT_ONLY_AFTER_SEPARATE_APPROVAL",
                "executed": False
            })

        symbol_reports.append({
            "symbol": symbol,
            "status": "PASS" if passed else "REVIEW_REQUIRED",
            "candidate_rows": len(candidate["rows"]),
            "candidate_unique_timestamps": len(candidate_epochs),
            "archive_rows": archive["rows"][symbol],
            "archive_unique_timestamps": len(archive_epochs),
            "timestamp_collisions": len(collisions),
            "collision_examples": collisions[:MAX_EXAMPLES],
            "archive_duplicate_timestamp_count": len(duplicate_archive_epochs),
            "archive_duplicate_examples": duplicate_archive_epochs[:MAX_EXAMPLES],
            "candidate_invalid_rows": candidate["invalid_rows"],
            "candidate_duplicate_rows": candidate["duplicate_rows"],
            "candidate_non_increasing_steps": candidate["non_increasing_steps"],
            "archive_invalid_rows": archive["invalid"][symbol],
            "archive_order_errors": archive["order_errors"][symbol],
            "archive_month_placement_errors": archive["month_errors"][symbol],
            "archive_cross_file_boundary_errors": archive["cross_file_errors"][symbol],
            "boundary": boundary,
            "checks": checks,
            "merge_eligible_pending_separate_approval": passed,
            "merge_executed": False
        })

    # Verify immutable checkout has not changed during this audit.
    post_hashes = {}
    for relative in archive["hashes"]:
        path = ARCHIVE_ROOT / relative
        post_hashes[relative] = sha256_file(path)
    hashes_unchanged = archive["hashes"] == post_hashes
    head_after = git_revision(ARCHIVE_ROOT.parent)
    immutable_checkout_unchanged = hashes_unchanged and archive["archive_head"] == head_after

    overall_pass = all_pass and immutable_checkout_unchanged
    report = {
        "phase": "6F-C.4",
        "title": "Archive Integration Readiness Audit",
        "version": "1.00",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "prerequisite": {
            "phase": "6F-C.3",
            "symbols_passed": c3.get("summary", {}).get("symbols_passed"),
            "symbols_requiring_review": c3.get("summary", {}).get("symbols_requiring_review"),
            "accepted": c3_pass
        },
        "archive": {
            "root": str(ARCHIVE_ROOT),
            "git_revision_before": archive["archive_head"],
            "git_revision_after": head_after,
            "target_symbol_files_scanned": len(archive["files"]),
            "archive_file_hashes_unchanged": hashes_unchanged,
            "immutable_checkout_unchanged": immutable_checkout_unchanged
        },
        "symbols": symbol_reports,
        "summary": {
            "symbols_audited": len(symbol_reports),
            "symbols_passed": sum(x["status"] == "PASS" for x in symbol_reports),
            "symbols_requiring_review": sum(x["status"] != "PASS" for x in symbol_reports),
            "candidate_rows_audited": sum(x["candidate_rows"] for x in symbol_reports),
            "timestamp_collisions": sum(x["timestamp_collisions"] for x in symbol_reports),
            "archive_duplicate_timestamps": sum(x["archive_duplicate_timestamp_count"] for x in symbol_reports),
            "merge_readiness": "READY_FOR_SEPARATE_APPROVAL" if overall_pass else "NOT_READY",
            "archive_merge_approved": False,
            "archive_modified": False,
            "merge_executed": False
        },
        "proposed_merge_procedure": [
            "Obtain explicit approval in a separate decision after reviewing this report.",
            "Create a new protected archive branch or immutable pre-merge snapshot.",
            "Re-run the full C.3 and C.4 checks against the exact candidate artifact and target archive revision.",
            "Append only non-colliding validated rows into their UTC month files.",
            "Sort each affected symbol-month file by epoch and preserve the exact five-column archive schema.",
            "Run the full archive integrity audit and compare before/after row counts and hashes.",
            "Reject and roll back the integration if any duplicate, ordering, OHLC, month-placement, or boundary check fails."
        ],
        "safety": {
            "authentication": False,
            "account_access": False,
            "trading_operations": "NONE",
            "external_transmission": False,
            "archive_read_only": True,
            "archive_modified": False,
            "candidate_data_merged": False,
            "archive_merge_approved": False,
            "missing_candles_synthesized": False,
            "writes_to": "reports/phase6f_c4 only"
        }
    }
    (OUT / "phase6f_c4_archive_integration_readiness.json").write_text(
        json.dumps(report, indent=2, sort_keys=True), encoding="utf-8"
    )
    with (OUT / "phase6f_c4_merge_manifest.csv").open("w", newline="", encoding="utf-8") as handle:
        columns = [
            "symbol", "month", "candidate_rows_to_consider",
            "target_archive_path", "action", "executed"
        ]
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(manifest_rows)

    print(json.dumps(report["summary"], indent=2), flush=True)
    for item in symbol_reports:
        print(
            f'{item["symbol"]}: {item["status"]}; candidate={item["candidate_rows"]}; '
            f'archive={item["archive_rows"]}; collisions={item["timestamp_collisions"]}; '
            f'boundary={item["boundary"]["candidate_archive_boundary_seconds"]}s',
            flush=True
        )
    return 0 if overall_pass else 1


if __name__ == "__main__":
    raise SystemExit(main())
