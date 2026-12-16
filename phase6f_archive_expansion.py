#!/usr/bin/env python3
"""D.A.T.E. Phase 6F — Historical Archive Expansion & Collection Plan.
READ ONLY. Analyses only the first 80% of each symbol's chronological rows.
The final 20% is counted for partition sizing but its row values are never parsed.
No network access, authentication, trading, or archive writes.
"""
import csv, hashlib, json, math, os
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ARCHIVE_ROOT = Path(os.environ.get("DATE_ARCHIVE_ROOT", "../archive/data"))
OUTPUT_ROOT = Path("reports/phase6f")
PREFIX_FRACTION = 0.80
CADENCE_SECONDS = 60
TARGET_DAYS = (30, 90, 180)

def utc(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()

def sha256_file(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024*1024), b""):
            h.update(chunk)
    return h.hexdigest()

def count_records(path):
    with path.open("r", newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        try: next(reader)
        except StopIteration: return 0
        return sum(1 for _ in reader)

def read_prefix(paths, limit):
    rows, invalid, duplicates, out_of_order = [], 0, 0, 0
    seen, previous = set(), None
    consumed = 0
    for path in paths:
        with path.open("r", newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            required = {"epoch","open","high","low","close"}
            if not reader.fieldnames or not required.issubset(reader.fieldnames):
                raise ValueError(f"{path}: required OHLC columns missing")
            for row in reader:
                if consumed >= limit: break
                consumed += 1
                try:
                    epoch = int(float(row["epoch"]))
                    o,h,l,c = (float(row[k]) for k in ("open","high","low","close"))
                    if epoch <= 0 or not all(math.isfinite(v) and v > 0 for v in (o,h,l,c)):
                        raise ValueError("invalid/non-positive values")
                    if h < max(o,c,l) or l > min(o,c,h):
                        raise ValueError("invalid OHLC relationship")
                    if epoch in seen:
                        duplicates += 1
                        continue
                    if previous is not None and epoch < previous:
                        out_of_order += 1
                    seen.add(epoch)
                    previous = epoch
                    rows.append((epoch,o,h,l,c))
                except (ValueError, TypeError, KeyError, OverflowError):
                    invalid += 1
            if consumed >= limit: break
    return rows, invalid, duplicates, out_of_order, consumed

def analyse_symbol(symbol, paths):
    counts = [count_records(p) for p in paths]
    total = sum(counts)
    prefix_limit = int(total * PREFIX_FRACTION)
    rows, invalid, duplicates, out_of_order, consumed = read_prefix(paths, prefix_limit)
    rows.sort(key=lambda r:r[0])
    epochs = [r[0] for r in rows]
    if not epochs:
        return {"symbol":symbol,"status":"NO_VALID_PREFIX_ROWS","source_records":total,
                "prefix_records":prefix_limit,"reserved_final_20pct_records":total-prefix_limit}, []
    intervals = [epochs[i]-epochs[i-1] for i in range(1,len(epochs))]
    positive = [d for d in intervals if d > 0]
    gaps = [d for d in positive if d > CADENCE_SECONDS]
    missing_minutes = sum(max(0, math.ceil(d/CADENCE_SECONDS)-1) for d in gaps)
    exact_pct = 100*sum(d == CADENCE_SECONDS for d in intervals)/len(intervals) if intervals else 0
    span_seconds = epochs[-1]-epochs[0]
    span_days = span_seconds/86400
    expected = max(0, round(span_seconds/CADENCE_SECONDS))
    coverage = min(100.0, 100*len(epochs)/expected) if expected else 100.0
    targets = {}
    for days in TARGET_DAYS:
        targets[f"additional_days_to_{days}d"] = round(max(0, days-span_days), 3)
        targets[f"additional_minutes_to_{days}d"] = max(0, days*1440-len(epochs))
    if invalid or duplicates or out_of_order or exact_pct < 95:
        status = "QUALITY_REVIEW_FIRST"
    elif span_days < 30:
        status = "BACKFILL_REQUIRED"
    elif span_days < 90:
        status = "PRIORITY_BACKFILL"
    elif span_days < 180:
        status = "EXTEND_TO_180D"
    else:
        status = "DEPTH_TARGET_MET_REQUIRES_REGIME_AUDIT"
    summary = {
        "symbol":symbol,"status":status,"source_records_total":total,
        "prefix_records_analysed":prefix_limit,
        "reserved_final_20pct_records_not_parsed":total-prefix_limit,
        "valid_unique_prefix_rows":len(rows),"invalid_prefix_rows":invalid,
        "duplicate_prefix_timestamps":duplicates,"out_of_order_prefix_rows":out_of_order,
        "prefix_first_utc":utc(epochs[0]),"prefix_last_utc":utc(epochs[-1]),
        "prefix_span_days":round(span_days,4),
        "median_interval_seconds":sorted(positive)[len(positive)//2] if positive else None,
        "exact_60s_interval_pct":round(exact_pct,3),
        "gap_intervals_over_60s":len(gaps),"estimated_missing_minutes_inside_prefix":missing_minutes,
        "longest_interval_seconds":max(positive) if positive else None,
        "estimated_time_coverage_pct":round(coverage,3),
        "source_files":[p.as_posix() for p in paths],
        "source_sha256":[sha256_file(p) for p in paths],
        **targets,
        "holdout_policy":"Final 20% source rows were not parsed; baseline research-data branch must remain immutable."
    }
    manifest = {"symbol":symbol,"baseline_prefix_start_utc":utc(epochs[0]),
                "baseline_prefix_end_utc":utc(epochs[-1]),
                "source_records_total":total,"prefix_records_analysed":prefix_limit,
                "reserved_final_20pct_records":total-prefix_limit,
                "source_files":[p.as_posix() for p in paths],
                "source_sha256":[sha256_file(p) for p in paths]}
    return summary, manifest

def write_csv(path, rows):
    if not rows:
        path.write_text("no_rows\n",encoding="utf-8"); return
    fields = list(dict.fromkeys(k for row in rows for k in row))
    with path.open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=fields); w.writeheader()
        for row in rows:
            w.writerow({k:json.dumps(v) if isinstance(v,(list,dict)) else v for k,v in row.items()})

def main():
    OUTPUT_ROOT.mkdir(parents=True,exist_ok=True)
    files=sorted(ARCHIVE_ROOT.rglob("*.csv"))
    grouped={}
    for path in files:
        grouped.setdefault(path.stem,[]).append(path)
    summaries,manifest,errors=[],[],[]
    for symbol,paths in sorted(grouped.items()):
        try:
            s,m=analyse_symbol(symbol,paths); summaries.append(s); manifest.append(m)
        except Exception as e:
            errors.append({"symbol":symbol,"files":[p.as_posix() for p in paths],"error":str(e)})
    summaries.sort(key=lambda x:(x.get("status","ZZZ"),x["symbol"]))
    write_csv(OUTPUT_ROOT/"phase6f_symbol_collection_plan.csv",summaries)
    report={
      "engine":"D.A.T.E. Phase 6F Historical Archive Expansion & Collection Plan",
      "version":"1.00","generated_at_utc":datetime.now(timezone.utc).isoformat(),
      "archive_root":str(ARCHIVE_ROOT),\n      "baseline_archive_commit":os.environ.get("DATE_ARCHIVE_COMMIT","NOT_PROVIDED"),
      "safety":{"read_only":True,"network_calls":0,"authentication":False,
        "trading_operations":"NONE","external_transmission":False,"archive_modified":False,
        "analysis_scope":"First 80% of each symbol's chronological CSV rows only",
        "holdout":"Final 20% row values are not parsed or evaluated"},
      "collection_targets_days":list(TARGET_DAYS),
      "collection_design":{
        "baseline":"Pin the current research-data branch commit and SHA-256 manifest before any expansion.",
        "staging":"Backfill must be collected into a separate staging branch/directory; do not write into research-data during collection.",
        "direction":"Historical backfill extends earlier than each symbol's earliest archived timestamp; normal incremental collection continues separately at the newest edge.",
        "deduplication":"Use (symbol, epoch) as the unique key; reject conflicting OHLC values and retain an audit log.",
        "merge":"Only after validation, create a separately reviewed expanded-archive snapshot; never rewrite the pinned baseline.",
        "holdout":"Freeze the Phase 6E baseline split and holdout by pinned commit plus per-symbol manifest. Do not recompute the old holdout as a percentage after adding older rows.",
        "api":"Deriv ticks_history supports explicit start/end, granularity and count. The server may return fewer rows than requested; paginate by returned timestamp, verify continuity and probe each symbol before bulk collection.",
        "rate_limits":"Requests whose start or end is more than 60 days old use the stricter historical-data bucket; pace requests and back off on errors.",
        "no_assumption":"Historical availability, maximum practical page size and symbol-specific depth must be verified by controlled read-only probes; do not assume every symbol offers 180 days."
      },
      "summary":{"csv_files_found":len(files),"symbols_found":len(grouped),
        "symbols_processed":len(summaries),"errors":len(errors),
        "readiness_counts":dict(Counter(s.get("status","ERROR") for s in summaries)),
        "prefix_rows_analysed":sum(s.get("valid_unique_prefix_rows",0) for s in summaries),
        "reserved_final_20pct_records_not_parsed":sum(s.get("reserved_final_20pct_records_not_parsed",0) for s in summaries)},
      "symbol_manifest":manifest,"errors":errors
    }
    (OUTPUT_ROOT/"phase6f_baseline_manifest.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(json.dumps(report["summary"],indent=2),flush=True)
    if errors: raise RuntimeError(f"{len(errors)} symbol archive groups failed; inspect report.")

if __name__=="__main__": main()
