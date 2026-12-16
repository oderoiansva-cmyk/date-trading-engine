#!/usr/bin/env python3
"""D.A.T.E. Phase 6F-C.1 — conservative market-session-aware gap audit.

This validator does NOT assume weekends are closed or open. It labels gaps
that overlap Saturday/Sunday as weekend-overlap candidates, but keeps them
unresolved until instrument-specific schedule evidence is available.
It never fills candles, changes the baseline archive, or approves a merge.
"""
import csv, json, os
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(os.environ.get("DATE_PHASE6FC_ROOT", "reports/phase6f_c/staging"))
OUT = Path("reports/phase6f_c1")
SYMBOLS = ["1HZ100V", "R_100", "WLDAUD"]
STEP = 60

def dt(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc)

def weekend_overlap(start, end):
    # Interval is [start, end); check each minute boundary's UTC date.
    cursor = start
    while cursor < end:
        if dt(cursor).weekday() >= 5:
            return True
        cursor += STEP
    return False

def main():
    OUT.mkdir(parents=True, exist_ok=True)
    results = []
    for symbol in SYMBOLS:
        path = ROOT / f"{symbol}_M1_candidate.csv"
        if not path.exists():
            results.append({"symbol": symbol, "status": "NO_CANDIDATE_FILE",
                            "candidate_file": str(path), "gaps": []})
            continue
        epochs = []
        with path.open("r", newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            required = {"symbol", "epoch", "open", "high", "low", "close"}
            if not reader.fieldnames or not required.issubset(reader.fieldnames):
                raise ValueError(f"{path}: required columns missing")
            for row in reader:
                e = int(row["epoch"])
                if e <= 0 or e % STEP:
                    raise ValueError(f"{path}: invalid M1 epoch {e}")
                epochs.append(e)
        epochs.sort()
        duplicates = len(epochs) - len(set(epochs))
        unique = sorted(set(epochs))
        gaps = []
        for a, b in zip(unique, unique[1:]):
            if b - a > STEP:
                gap_start, gap_end = a + STEP, b
                overlaps_weekend = weekend_overlap(gap_start, gap_end)
                gaps.append({
                    "last_observed_epoch": a,
                    "next_observed_epoch": b,
                    "missing_minutes": (b-a)//STEP - 1,
                    "gap_start_utc": dt(gap_start).isoformat(),
                    "gap_end_utc": dt(gap_end).isoformat(),
                    "classification": "WEEKEND_OVERLAP_UNVERIFIED" if overlaps_weekend else "NON_WEEKEND_GAP_UNVERIFIED",
                    "schedule_evidence": "NOT_CHECKED",
                    "excluded_from_gap_count": False
                })
        weekend_candidates = sum(g["classification"] == "WEEKEND_OVERLAP_UNVERIFIED" for g in gaps)
        results.append({
            "symbol": symbol,
            "candidate_rows": len(epochs),
            "unique_rows": len(unique),
            "duplicate_rows": duplicates,
            "irregular_intervals": len(gaps),
            "weekend_overlap_candidates": weekend_candidates,
            "non_weekend_gaps": len(gaps)-weekend_candidates,
            "status": "DIAGNOSTIC_ONLY",
            "merge_approved": False,
            "gaps": gaps
        })
    report = {
        "phase": "6F-C.1",
        "method": "Conservative session-aware gap classification",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "rules": {
            "weekend_is_automatically_closed": False,
            "weekend_overlap_is_automatically_excluded": False,
            "unknown_schedule_gaps_remain_unresolved": True,
            "missing_candles_are_never_synthesized": True,
            "baseline_archive_modified": False,
            "trading_operations": "NONE",
            "external_transmission": False
        },
        "symbols": results,
        "summary": {
            "symbols_checked": len(results),
            "symbols_with_candidates": sum(x["status"] != "NO_CANDIDATE_FILE" for x in results),
            "total_gaps": sum(x.get("irregular_intervals", 0) for x in results),
            "weekend_overlap_candidates": sum(x.get("weekend_overlap_candidates", 0) for x in results),
            "non_weekend_gaps": sum(x.get("non_weekend_gaps", 0) for x in results),
            "archive_merge_approved": False
        }
    }
    (OUT / "phase6f_c1_session_gap_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    with (OUT / "phase6f_c1_gap_register.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["symbol","gap_start_utc","gap_end_utc","missing_minutes","classification","schedule_evidence","excluded_from_gap_count"])
        for item in results:
            for gap in item.get("gaps", []):
                w.writerow([item["symbol"],gap["gap_start_utc"],gap["gap_end_utc"],gap["missing_minutes"],gap["classification"],gap["schedule_evidence"],gap["excluded_from_gap_count"]])
    print(json.dumps(report["summary"], indent=2), flush=True)

if __name__ == "__main__":
    main()
