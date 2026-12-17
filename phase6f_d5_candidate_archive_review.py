#!/usr/bin/env python3
"""D.A.T.E. Phase 6F-D.5 — independent Wave 1 candidate/archive review.

Validates the immutable D.4 staging artifact against research-data.
No archive writes, no candle repair, no trading.
"""
import csv, json, math
from pathlib import Path
from datetime import datetime, timezone

ROOT = Path(".")
ARCHIVE = ROOT / "archive" / "data" / "2026-12"
CANDIDATES = ROOT / "d4_artifact" / "staging"
SOURCE_REPORT = ROOT / "d4_artifact" / "phase6f_d4_collection_report.json"
OUT = ROOT / "reports" / "phase6f_d5"
SYMBOLS = ["BOOM100", "CRASH100", "JD10", "RB100", "RDBEAR", "R_10", "stpRNG"]

def read_csv(path):
    with path.open(newline="") as f:
        return list(csv.DictReader(f))

def valid_ohlc(r):
    try:
        o,h,l,c = (float(r[k]) for k in ("open","high","low","close"))
        return all(math.isfinite(x) for x in (o,h,l,c)) and l <= min(o,c) <= max(o,c) <= h
    except Exception:
        return False

def main():
    OUT.mkdir(parents=True, exist_ok=True)
    source = json.loads(SOURCE_REPORT.read_text())
    by_symbol = {x["symbol"]: x for x in source["symbols"]}
    results = []
    for symbol in SYMBOLS:
        report = by_symbol[symbol]
        cand_path = CANDIDATES / f"{symbol}_M1_backfill_candidate.csv"
        base_path = ARCHIVE / f"{symbol}.csv"
        crows = read_csv(cand_path)
        brows = read_csv(base_path)
        epochs = []
        malformed = 0
        for r in crows:
            try:
                e = int(r["epoch"])
                epochs.append(e)
                malformed += not valid_ohlc(r)
            except Exception:
                malformed += 1
        base_epochs = [int(r["epoch"]) for r in brows]
        base_min = min(base_epochs)
        base_max = max(base_epochs)
        counts = {}
        for e in epochs:
            counts[e] = counts.get(e, 0) + 1
        duplicates = sum(n-1 for n in counts.values() if n > 1)
        ordered = all(epochs[i] < epochs[i+1] for i in range(len(epochs)-1))
        collisions = len(set(epochs) & set(base_epochs))
        outside = sum(e >= base_min for e in epochs)
        expected_start = int(report["candidate_start_utc"].replace("T"," ").replace("+00:00","").replace("Z","") and datetime.fromisoformat(report["candidate_start_utc"]).timestamp())
        expected_end = int(datetime.fromisoformat(report["candidate_end_utc"]).timestamp())
        expected_grid = set(range(expected_start, expected_end + 60, 60))
        observed = set(epochs)
        missing = sorted(expected_grid - observed)
        extra = sorted(observed - expected_grid)
        intervals = [epochs[i+1]-epochs[i] for i in range(len(epochs)-1)]
        irregular = sum(x != 60 for x in intervals)
        checks = {
            "file_present": cand_path.exists(),
            "baseline_present": base_path.exists(),
            "candidate_rows_match_report": len(crows) == report["unique_candidate_rows"],
            "ohlc_valid": malformed == 0,
            "timestamps_unique": duplicates == 0,
            "timestamps_strictly_ordered": ordered,
            "no_archive_timestamp_collisions": collisions == 0,
            "strictly_before_archive_boundary": outside == 0,
            "no_outside_expected_window": len(extra) == 0,
            "complete_expected_minute_grid": len(missing) == 0,
            "continuous_m1_sequence": irregular == 0,
        }
        results.append({
            "symbol": symbol, "candidate_rows": len(crows),
            "source_report_expected_rows": report["expected_rows"],
            "baseline_rows": len(brows), "baseline_first_epoch": base_min,
            "baseline_last_epoch": base_max,
            "candidate_first_epoch": min(epochs) if epochs else None,
            "candidate_last_epoch": max(epochs) if epochs else None,
            "ohlc_invalid_rows": int(malformed), "duplicate_rows": duplicates,
            "archive_collisions": collisions, "at_or_after_archive_boundary": outside,
            "missing_expected_minutes": len(missing),
            "first_missing_utc": datetime.fromtimestamp(missing[0], timezone.utc).isoformat() if missing else None,
            "last_missing_utc": datetime.fromtimestamp(missing[-1], timezone.utc).isoformat() if missing else None,
            "extra_timestamps": len(extra), "irregular_intervals": irregular,
            "checks": checks,
            "status": "PASS" if all(checks.values()) else "REVIEW_REQUIRED",
        })
    passed = sum(x["status"] == "PASS" for x in results)
    report = {
        "project":"D.A.T.E.","phase":"6F-D.5","version":"1.00",
        "generated_at_utc":datetime.now(timezone.utc).isoformat(),
        "source_d4_run_id":50059096827,
        "symbols_reviewed":len(results),"symbols_passed":passed,
        "symbols_requiring_review":len(results)-passed,
        "candidate_rows":sum(x["candidate_rows"] for x in results),
        "archive_modified":False,"holdout_modified":False,
        "merge_authorized":False,
        "integration_readiness":"READY_FOR_APPROVAL" if passed==len(results) else "NOT_READY_INCOMPLETE_OR_REVIEW_REQUIRED",
        "results":results,
        "safety":{"read_only":True,"trading_operations":"NONE",
                  "external_transmission_of_archive_ohlc":False,
                  "archive_branch_write":False}
    }
    (OUT/"phase6f_d5_candidate_archive_review.json").write_text(json.dumps(report,indent=2)+"\n")
    with (OUT/"phase6f_d5_candidate_archive_review.csv").open("w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=["symbol","status","candidate_rows","source_report_expected_rows",
          "baseline_rows","missing_expected_minutes","irregular_intervals","archive_collisions",
          "at_or_after_archive_boundary","ohlc_invalid_rows","duplicate_rows"])
        w.writeheader()
        for x in results:
            w.writerow({k:x.get(k) for k in w.fieldnames})
    print(json.dumps({k:report[k] for k in ("symbols_reviewed","symbols_passed",
      "symbols_requiring_review","candidate_rows","integration_readiness")},indent=2))

if __name__ == "__main__":
    main()
