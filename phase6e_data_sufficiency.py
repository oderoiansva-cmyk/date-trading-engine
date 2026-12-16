#!/usr/bin/env python3
"""D.A.T.E. Phase 6E: historical data sufficiency and regime coverage.
READ ONLY. Analyses only the first 80% of each chronological CSV.
The final 20% is reserved and never parsed into OHLC records or evaluated.
No network, authentication, trading, or archive writes.
"""
import csv, json, math, os, statistics
from collections import Counter, defaultdict
from datetime import datetime, timezone

ARCHIVE_ROOT = os.environ.get("DATE_ARCHIVE_ROOT", "../archive/data")
OUTPUT_ROOT = "reports/phase6e"
DISCOVERY_VALIDATION_FRACTION = 0.80
EXPECTED_CADENCE_SECONDS = 60
ROLLING_RANGE_WINDOW = 60
INDEPENDENCE_BLOCK_BARS = 20
REGIME_LOW_Q = 1/3
REGIME_HIGH_Q = 2/3


def iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def count_csv_records(path):
    # Count records without parsing their field values. Used only to locate the
    # 80% boundary; rows in the reserved final 20% are not loaded or evaluated.
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        try:
            next(reader)
        except StopIteration:
            return 0
        return sum(1 for _ in reader)


def load_analysis_prefix(path, total_records):
    limit = int(total_records * DISCOVERY_VALIDATION_FRACTION)
    rows, invalid = [], 0
    duplicate_epochs = 0
    seen = set()
    previous_epoch = None
    out_of_order = 0
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        need = {"epoch", "open", "high", "low", "close"}
        if not reader.fieldnames or not need.issubset(reader.fieldnames):
            raise ValueError("Missing required OHLC columns")
        for index, r in enumerate(reader):
            if index >= limit:
                break
            try:
                epoch = int(float(r["epoch"]))
                o, h, l, c = (float(r[k]) for k in ("open", "high", "low", "close"))
                if epoch <= 0 or not all(math.isfinite(x) and x > 0 for x in (o,h,l,c)):
                    raise ValueError("Non-finite or non-positive OHLC/epoch")
                if h < max(o,c,l) or l > min(o,c,h):
                    raise ValueError("Invalid OHLC high/low relationship")
                if epoch in seen:
                    duplicate_epochs += 1
                    continue
                seen.add(epoch)
                if previous_epoch is not None and epoch < previous_epoch:
                    out_of_order += 1
                previous_epoch = epoch
                rows.append((epoch,o,h,l,c))
            except (ValueError, TypeError, OverflowError, KeyError):
                invalid += 1
    # Sorting is deterministic, but out-of-order source rows remain counted.
    rows.sort(key=lambda x: x[0])
    return rows, invalid, duplicate_epochs, out_of_order, limit


def quantile(values, q):
    if not values:
        return None
    vals = sorted(values)
    pos = (len(vals)-1)*q
    lo, hi = math.floor(pos), math.ceil(pos)
    return vals[lo] if lo == hi else vals[lo] + (vals[hi]-vals[lo])*(pos-lo)


def rolling_median_range(rows, window):
    ranges = [r[2]-r[3] for r in rows]
    result = [None] * len(rows)
    for i in range(window-1, len(rows)):
        sample = ranges[i-window+1:i+1]
        result[i] = statistics.median(sample)
    return result


def classify_regimes(rows):
    """Descriptive per-symbol volatility regimes, thresholds fit only to prefix."""
    rolling = rolling_median_range(rows, ROLLING_RANGE_WINDOW)
    usable = [x for x in rolling if x is not None and x > 0]
    if len(usable) < ROLLING_RANGE_WINDOW:
        return rolling, [], None, None
    q1, q2 = quantile(usable, REGIME_LOW_Q), quantile(usable, REGIME_HIGH_Q)
    labels = []
    for value in rolling:
        if value is None:
            labels.append(None)
        elif value <= q1:
            labels.append("LOW_VOLATILITY")
        elif value <= q2:
            labels.append("MID_VOLATILITY")
        else:
            labels.append("HIGH_VOLATILITY")
    return rolling, labels, q1, q2


def summarize_symbol(path, symbol):
    total_records = count_csv_records(path)
    if total_records == 0:
        return {"symbol":symbol,"status":"EMPTY_FILE","source_records":0}, [], []
    rows, invalid, duplicates, out_of_order, analysed_limit = load_analysis_prefix(path, total_records)
    if not rows:
        return {"symbol":symbol,"status":"NO_VALID_PREFIX_ROWS","source_records":total_records,
                "prefix_records_reserved_for_analysis":analysed_limit,
                "invalid_rows_prefix":invalid,"duplicate_timestamps_prefix":duplicates}, [], []
    epochs = [r[0] for r in rows]
    deltas = [epochs[i]-epochs[i-1] for i in range(1,len(epochs))]
    delta_counts = Counter(deltas)
    positive_deltas = [d for d in deltas if d > 0]
    gap_intervals = [d for d in positive_deltas if d > EXPECTED_CADENCE_SECONDS]
    missing_minutes = sum(max(0, math.ceil(d/EXPECTED_CADENCE_SECONDS)-1) for d in gap_intervals)
    exact_cadence_pct = 100*sum(d == EXPECTED_CADENCE_SECONDS for d in deltas)/len(deltas) if deltas else 0.0
    span_days = (epochs[-1]-epochs[0])/86400 if len(epochs)>1 else 0.0
    calendar_days = len({datetime.fromtimestamp(e,timezone.utc).date().isoformat() for e in epochs})
    daily = Counter(datetime.fromtimestamp(e,timezone.utc).date().isoformat() for e in epochs)
    expected_minutes = max(0, round((epochs[-1]-epochs[0])/EXPECTED_CADENCE_SECONDS))
    coverage_pct = 100*len(epochs)/expected_minutes if expected_minutes else 100.0
    rolling, labels, q1, q2 = classify_regimes(rows)

    # Count independent, non-overlapping 20-bar blocks, not overlapping signals.
    block_rows = []
    regime_blocks = Counter()
    for start in range(0, len(rows)-INDEPENDENCE_BLOCK_BARS+1, INDEPENDENCE_BLOCK_BARS):
        end = start+INDEPENDENCE_BLOCK_BARS
        block_labels = [x for x in labels[start:end] if x is not None]
        if not block_labels:
            continue
        regime = Counter(block_labels).most_common(1)[0][0]
        regime_blocks[regime] += 1
        block_rows.append({"symbol":symbol,"block_index":start//INDEPENDENCE_BLOCK_BARS,
                           "start_utc":iso(epochs[start]),"end_utc":iso(epochs[end-1]),
                           "regime":regime,"bars":INDEPENDENCE_BLOCK_BARS})

    regime_counts = Counter(x for x in labels if x is not None)
    regime_rows = []
    total_regime_bars = sum(regime_counts.values())
    for regime in ("LOW_VOLATILITY","MID_VOLATILITY","HIGH_VOLATILITY"):
        count = regime_counts.get(regime,0)
        regime_rows.append({"symbol":symbol,"regime":regime,"rolling_bars":count,
            "rolling_bar_share_pct":round(100*count/total_regime_bars,3) if total_regime_bars else None,
            "independent_20bar_blocks":regime_blocks.get(regime,0),
            "threshold_low":q1,"threshold_high":q2,
            "classification_note":"Within-symbol rolling 60-bar median range terciles; descriptive, not predictive"})
    # Readiness is a data-quality label, never a trading or edge score.
    if len(rows) < 500 or span_days < 1:
        readiness = "VERY_LIMITED"
    elif exact_cadence_pct < 95 or invalid or duplicates or out_of_order:
        readiness = "QUALITY_REVIEW_REQUIRED"
    elif span_days < 30 or min(regime_blocks.get(k,0) for k in
            ("LOW_VOLATILITY","MID_VOLATILITY","HIGH_VOLATILITY")) < 10:
        readiness = "MORE_HISTORY_OR_REGIME_COVERAGE_NEEDED"
    else:
        readiness = "RESEARCH_READY_FOR_NEXT_AUDIT"
    summary = {
        "symbol":symbol,"status":"PROCESSED","source_records_total":total_records,
        "prefix_records_analysed":analysed_limit,"valid_unique_prefix_rows":len(rows),
        "reserved_final_20pct_records_not_parsed":total_records-analysed_limit,
        "invalid_rows_prefix":invalid,"duplicate_timestamps_prefix":duplicates,
        "out_of_order_rows_prefix":out_of_order,"first_utc_prefix":iso(epochs[0]),
        "last_utc_prefix":iso(epochs[-1]),"span_days_prefix":round(span_days,4),
        "calendar_days_covered_prefix":calendar_days,
        "median_interval_seconds":statistics.median(positive_deltas) if positive_deltas else None,
        "exact_60s_interval_pct":round(exact_cadence_pct,3),
        "gap_intervals_over_60s":len(gap_intervals),"estimated_missing_minutes":missing_minutes,
        "longest_interval_seconds":max(positive_deltas) if positive_deltas else None,
        "estimated_time_coverage_pct":round(min(100.0,coverage_pct),3),
        "daily_rows_min":min(daily.values()),"daily_rows_median":statistics.median(daily.values()),
        "daily_rows_max":max(daily.values()),"nonoverlap_20bar_blocks":len(block_rows),
        "low_volatility_blocks":regime_blocks.get("LOW_VOLATILITY",0),
        "mid_volatility_blocks":regime_blocks.get("MID_VOLATILITY",0),
        "high_volatility_blocks":regime_blocks.get("HIGH_VOLATILITY",0),
        "readiness_class":readiness,
        "readiness_is_not_edge_or_profitability":"TRUE"
    }
    return summary, regime_rows, block_rows


def write_csv(path, rows):
    if not rows:
        with open(path,"w",encoding="utf-8") as f: f.write("no_rows\n")
        return
    fields = list(dict.fromkeys(k for row in rows for k in row))
    with open(path,"w",newline="",encoding="utf-8") as f:
        writer=csv.DictWriter(f,fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def self_test():
    rows=[]
    for i in range(240):
        p=100+i*0.01
        rows.append((1700000000+i*60,p,p+0.02,p-0.02,p+0.005))
    rolling, labels, q1, q2 = classify_regimes(rows)
    assert len(rolling)==240 and len(labels)==240
    assert all(x in ("LOW_VOLATILITY","MID_VOLATILITY","HIGH_VOLATILITY") for x in labels[59:])
    assert q1 is not None and q2 is not None
    assert len(range(0,240-INDEPENDENCE_BLOCK_BARS+1,INDEPENDENCE_BLOCK_BARS))==12
    return {"status":"PASS","checks":4}


def main():
    os.makedirs(OUTPUT_ROOT,exist_ok=True)
    test=self_test()
    files=[]
    for root,_,names in os.walk(ARCHIVE_ROOT):
        for name in names:
            if name.lower().endswith(".csv"):
                files.append(os.path.join(root,name))
    if not files:
        raise RuntimeError("No historical OHLC CSV files found under "+ARCHIVE_ROOT)
    summaries, regimes, blocks, errors = [], [], [], []
    for path in sorted(files):
        symbol=os.path.splitext(os.path.basename(path))[0]
        try:
            summary, regime_rows, block_rows=summarize_symbol(path,symbol)
            summaries.append(summary); regimes.extend(regime_rows); blocks.extend(block_rows)
        except Exception as exc:
            errors.append({"file":os.path.relpath(path,ARCHIVE_ROOT),"error":str(exc)})
    summaries.sort(key=lambda x:(x.get("readiness_class","ZZZ"),x.get("symbol","")))
    write_csv(os.path.join(OUTPUT_ROOT,"phase6e_symbol_readiness.csv"),summaries)
    write_csv(os.path.join(OUTPUT_ROOT,"phase6e_regime_coverage.csv"),regimes)
    write_csv(os.path.join(OUTPUT_ROOT,"phase6e_independent_blocks.csv"),blocks)
    processed=[x for x in summaries if x.get("status")=="PROCESSED"]
    classes=Counter(x["readiness_class"] for x in processed)
    report={
      "engine":"D.A.T.E. Phase 6E Historical Data Sufficiency and Regime Coverage",
      "version":"1.00","generated_at_utc":datetime.now(timezone.utc).isoformat(),
      "safety":{"read_only":True,"authentication":False,"trading_operations":"NONE",
        "external_transmission":False,"archive_modified":False,
        "analysis_scope":"First 80% of chronological source records only",
        "blind_holdout":"Final 20% record values are not parsed into OHLC rows, features, regimes, statistics, or reports"},
      "method":{
        "source":"Existing immutable one-minute OHLC CSV archive",
        "prefix_selection":"Count CSV records, then parse only the first floor(80% of records); final 20% row values are not read into analysis",
        "integrity":"Positive finite OHLC, high/low relationship, duplicate timestamps, out-of-order rows",
        "continuity":"Expected 60-second cadence; interval gaps and estimated missing minutes",
        "coverage":"UTC start/end, elapsed days, calendar days, daily row distribution, estimated time coverage",
        "regimes":"Per-symbol rolling 60-bar median range; low/mid/high terciles fitted only on analysed prefix",
        "independence":"Non-overlapping 20-bar blocks assigned the majority rolling-volatility regime; counts are coverage units, not independent trade outcomes",
        "readiness":"Data-readiness categories only; no ranking by returns, no strategy tests, no edge/profitability inference",
        "limitations":"CSV record counting assumes one logical OHLC record per physical CSV record; per-symbol volatility terciles are relative and do not establish common market regimes; 20-bar blocks are coarse coverage units; archive timestamps and cadence assumptions require source verification"
      },
      "self_test":test,
      "summary":{"csv_files_found":len(files),"symbols_processed":len(processed),
        "file_errors":len(errors),"readiness_class_counts":dict(classes),
        "prefix_rows_analysed":sum(x.get("valid_unique_prefix_rows",0) for x in processed),
        "reserved_final_20pct_records_not_parsed":sum(x.get("reserved_final_20pct_records_not_parsed",0) for x in summaries),
        "symbols_with_all_three_regime_blocks_ge_10":sum(all(x.get(k,0)>=10 for k in
          ("low_volatility_blocks","mid_volatility_blocks","high_volatility_blocks")) for x in processed),
        "trading_candidates_tested":0,"blind_holdout_evaluated_rows":0},
      "errors":errors
    }
    with open(os.path.join(OUTPUT_ROOT,"phase6e_report.json"),"w",encoding="utf-8") as f:
        json.dump(report,f,indent=2)
    print(json.dumps(report["summary"],indent=2),flush=True)
    if errors: print("WARNING: inspect phase6e_report.json for file errors",flush=True)


if __name__=="__main__":
    main()
