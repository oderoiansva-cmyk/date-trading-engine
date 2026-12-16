#!/usr/bin/env python3
"""D.A.T.E. Phase 6B: deduplicated event study and matched-instrument baselines.
READ ONLY. No network, authentication, trading, or archive modification.
"""
import csv, json, math, os, statistics
from collections import defaultdict
from datetime import datetime, timezone

ARCHIVE_ROOT = os.environ.get("DATE_ARCHIVE_ROOT", "../archive/data")
OUTPUT_ROOT = "reports/phase6b"
LOOKBACK = 20
HORIZONS = (5, 10, 20, 50)
DISCOVERY_FRACTION = 0.60
VALIDATION_FRACTION = 0.80
CLUSTER_COOLDOWN_BARS = 20
MIN_REPORT_N = 30

def iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()

def load_rows(path):
    out = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        need = {"epoch", "open", "high", "low", "close"}
        if not reader.fieldnames or not need.issubset(reader.fieldnames):
            raise ValueError("Missing required OHLC columns")
        for r in reader:
            try:
                e = int(float(r["epoch"]))
                o,h,l,c = (float(r[k]) for k in ("open","high","low","close"))
                if e > 0 and all(math.isfinite(x) and x > 0 for x in (o,h,l,c)) and h >= max(o,c,l) and l <= min(o,c,h):
                    out.append((e,o,h,l,c))
            except (ValueError, TypeError, OverflowError):
                continue
    out.sort(key=lambda x:x[0])
    dedup=[]; last=None
    for r in out:
        if r[0] != last:
            dedup.append(r); last=r[0]
    return dedup

def classify(i, rows, ranges):
    e,o,h,l,c = rows[i]
    prev = rows[i-LOOKBACK:i]
    avg = sum(ranges[i-LOOKBACK:i])/LOOKBACK
    span = h-l
    if avg <= 0 or span <= 0:
        return [], False
    body=c-o
    lower=min(o,c)-l
    upper=h-max(o,c)
    ph=max(x[2] for x in prev)
    pl=min(x[3] for x in prev)
    compression=(sum(ranges[i-5:i])/5)/avg
    context = compression <= 0.65
    signals=[]
    if span >= 1.8*avg and body != 0:
        signals.append(("RANGE_IMPULSE",1 if body>0 else -1))
    if c > ph:
        signals.append(("20_BAR_BREAKOUT",1))
    elif c < pl:
        signals.append(("20_BAR_BREAKOUT",-1))
    if lower/span >= .60 and (c-l)/span >= .60:
        signals.append(("LOWER_WICK_REJECTION",1))
    if upper/span >= .60 and (h-c)/span >= .60:
        signals.append(("UPPER_WICK_REJECTION",-1))
    return signals, context

def outcome(rows, i, horizon, direction):
    entry=rows[i][4]
    window=rows[i+1:i+horizon+1]
    close=window[-1][4]
    ret=direction*(close-entry)/entry*10000.0
    if direction == 1:
        mfe=(max(x[2] for x in window)-entry)/entry*10000.0
        mae=(min(x[3] for x in window)-entry)/entry*10000.0
    else:
        mfe=(entry-min(x[3] for x in window))/entry*10000.0
        mae=(entry-max(x[2] for x in window))/entry*10000.0
    return ret,mfe,mae

def aggregate(key, values, kind):
    rets=[x[0] for x in values]
    n=len(rets)
    return {"symbol":key[0],"pattern":key[1] if kind=="EVENT" else "ALL_ELIGIBLE_BARS",
            "direction":key[2],"horizon_minutes":key[3],"partition":key[4],"sample_type":kind,
            "observations":n,"positive_close_count":sum(x>0 for x in rets),
            "positive_close_rate_pct":round(100*sum(x>0 for x in rets)/n,3) if n else None,
            "mean_signed_return_bps":round(statistics.fmean(rets),5) if n else None,
            "median_signed_return_bps":round(statistics.median(rets),5) if n else None,
            "mean_mfe_bps":round(statistics.fmean(x[1] for x in values),5) if n else None,
            "mean_mae_bps":round(statistics.fmean(x[2] for x in values),5) if n else None,
            "sample_flag":"DESCRIPTIVE_ONLY" if n<MIN_REPORT_N else "MEETS_MINIMUM_COUNT"}

def write_csv(path, rows):
    if not rows: return
    with open(path,"w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0].keys()))
        w.writeheader(); w.writerows(rows)

def process(symbol, rows):
    n=len(rows)
    if n < LOOKBACK+max(HORIZONS)+3:
        return [],[],[],{"symbol":symbol,"rows":n,"status":"INSUFFICIENT_HISTORY"}
    epochs=[r[0] for r in rows]
    ranges=[r[2]-r[3] for r in rows]
    c1=int((n-1)*DISCOVERY_FRACTION)
    c2=int((n-1)*VALIDATION_FRACTION)
    raw=[]; baseline=defaultdict(list); event_values=defaultdict(list)
    last_kept={}
    previous_partition=None
    candidate_count=0; gap_skips=0; eligible=0
    # The last 20% is never inspected for signals or outcomes.
    for i in range(LOOKBACK,c2):
        partition="DISCOVERY" if i<c1 else "VALIDATION"
        if partition != previous_partition:
            last_kept.clear()  # never let a discovery cluster suppress validation
            previous_partition=partition
        part_end=c1 if partition=="DISCOVERY" else c2
        if any(epochs[j]-epochs[j-1] != 60 for j in range(i-LOOKBACK+1,i+1)):
            gap_skips+=1; continue
        # Keep only starts whose longest outcome is fully within their partition.
        if i+max(HORIZONS) >= part_end:
            continue
        if any(epochs[j]-epochs[j-1] != 60 for j in range(i+1,i+max(HORIZONS)+1)):
            gap_skips+=1; continue
        eligible+=1
        # Unconditional directional baseline at every eligible timestamp.
        for direction,dname in ((1,"UP"),(-1,"DOWN")):
            for h in HORIZONS:
                v=outcome(rows,i,h,direction)
                baseline[(symbol,dname,h,partition)].append(v)
        signals,compression_context=classify(i,rows,ranges)
        for pattern,direction in signals:
            candidate_count+=1
            dname="UP" if direction==1 else "DOWN"
            cluster_key=(pattern,dname)
            previous=last_kept.get(cluster_key)
            # First trigger wins. Selection uses no future price information.
            if previous is not None and i-previous < CLUSTER_COOLDOWN_BARS:
                continue
            last_kept[cluster_key]=i
            row={"symbol":symbol,"pattern":pattern,"direction":dname,"event_epoch":epochs[i],
                 "event_utc":iso(epochs[i]),"partition":partition,"entry_close":round(rows[i][4],8),
                 "compression_context":compression_context,"cluster_cooldown_bars":CLUSTER_COOLDOWN_BARS}
            for h in HORIZONS:
                ret,mfe,mae=outcome(rows,i,h,direction)
                event_values[(symbol,pattern,dname,h,partition)].append((ret,mfe,mae))
                row[f"return_{h}m_bps"]=round(ret,5)
                row[f"mfe_{h}m_bps"]=round(mfe,5)
                row[f"mae_{h}m_bps"]=round(mae,5)
            raw.append(row)
    # Aggregate event groups and their matching same-symbol/direction/horizon/partition baseline.
    event_summary=[]
    for key,vals in sorted(event_values.items()):
        event_summary.append(aggregate(key,vals,"EVENT"))
    baseline_summary=[]
    for key,vals in sorted(baseline.items()):
        baseline_summary.append(aggregate((key[0],"",key[1],key[2],key[3]),vals,"BASELINE"))
    base_map={(x["symbol"],x["direction"],x["horizon_minutes"],x["partition"]):x for x in baseline_summary}
    comparisons=[]
    for x in event_summary:
        b=base_map.get((x["symbol"],x["direction"],x["horizon_minutes"],x["partition"]))
        if not b: continue
        comparisons.append({"symbol":x["symbol"],"pattern":x["pattern"],"direction":x["direction"],
            "horizon_minutes":x["horizon_minutes"],"partition":x["partition"],
            "event_n":x["observations"],"baseline_n":b["observations"],
            "event_positive_rate_pct":x["positive_close_rate_pct"],
            "baseline_positive_rate_pct":b["positive_close_rate_pct"],
            "positive_rate_delta_pp":round(x["positive_close_rate_pct"]-b["positive_close_rate_pct"],3),
            "event_mean_return_bps":x["mean_signed_return_bps"],
            "baseline_mean_return_bps":b["mean_signed_return_bps"],
            "mean_return_delta_bps":round(x["mean_signed_return_bps"]-b["mean_signed_return_bps"],5),
            "event_mean_mfe_bps":x["mean_mfe_bps"],"event_mean_mae_bps":x["mean_mae_bps"],
            "baseline_mean_mfe_bps":b["mean_mfe_bps"],"baseline_mean_mae_bps":b["mean_mae_bps"],
            "interpretation":"DESCRIPTIVE_COMPARISON_NOT_CAUSAL"})
    meta={"symbol":symbol,"rows":n,"first_utc":iso(epochs[0]),"last_utc":iso(epochs[-1]),
          "span_days":round((epochs[-1]-epochs[0])/86400,4),"discovery_end_utc":iso(epochs[c1]),
          "validation_end_utc":iso(epochs[c2]),"blind_holdout_reserved_rows":n-c2,
          "eligible_baseline_start_bars":eligible,"candidate_signals_before_dedup":candidate_count,
          "deduplicated_event_rows":len(raw),"signals_removed_by_cooldown":candidate_count-len(raw),
          "gap_or_history_skips":gap_skips,"status":"PROCESSED"}
    return raw,event_summary,baseline_summary,meta,comparisons

def self_test():
    # Deterministic flat series: no directional pattern events, valid zero-return baseline.
    rows=[]
    for i in range(300):
        e=1700000000+i*60
        rows.append((e,100.0,100.1,99.9,100.0))
    assert classify(25,rows,[r[2]-r[3] for r in rows])[0] == []
    ret,mfe,mae=outcome(rows,25,5,1)
    assert abs(ret)<1e-9 and mfe>0 and mae<0
    assert len(rows)>LOOKBACK+max(HORIZONS)
    return {"self_test":"PASS","checks":["flat-series-no-false-pattern","zero-directional-return","excursion-signs","history-window"]}

def main():
    os.makedirs(OUTPUT_ROOT,exist_ok=True)
    tests=self_test()
    files=[]
    for root,_,names in os.walk(ARCHIVE_ROOT):
        for name in names:
            if name.lower().endswith(".csv"):
                files.append(os.path.join(root,name))
    if not files:
        raise RuntimeError("No historical OHLC CSV files found under "+ARCHIVE_ROOT)
    all_events=[]; all_event_summary=[]; all_baseline=[]; all_comparisons=[]; symbols=[]; errors=[]
    for path in sorted(files):
        symbol=os.path.splitext(os.path.basename(path))[0]
        try:
            rows=load_rows(path)
            result=process(symbol,rows)
            if len(result)==5:
                ev,es,bs,meta,comp=result
                all_events.extend(ev); all_event_summary.extend(es); all_baseline.extend(bs); all_comparisons.extend(comp)
            else:
                ev,es,bs,meta=result
            meta["source_file"]=os.path.relpath(path,ARCHIVE_ROOT).replace(os.sep,"/")
            symbols.append(meta)
        except Exception as exc:
            errors.append({"file":os.path.relpath(path,ARCHIVE_ROOT),"error":str(exc)})
    write_csv(os.path.join(OUTPUT_ROOT,"phase6b_deduplicated_events.csv"),all_events)
    write_csv(os.path.join(OUTPUT_ROOT,"phase6b_event_summary.csv"),all_event_summary)
    write_csv(os.path.join(OUTPUT_ROOT,"phase6b_baseline_summary.csv"),all_baseline)
    write_csv(os.path.join(OUTPUT_ROOT,"phase6b_event_vs_baseline.csv"),all_comparisons)
    write_csv(os.path.join(OUTPUT_ROOT,"phase6b_symbols.csv"),symbols)
    report={"engine":"D.A.T.E. Phase 6B Historical Edge Quality Audit","version":"1.00",
      "generated_at_utc":datetime.now(timezone.utc).isoformat(),
      "safety":{"read_only":True,"authentication":False,"trading_operations":"NONE","external_transmission":False,
                "archive_modified":False,"blind_holdout":"RESERVED_NOT_EVALUATED; rows are loaded only to establish chronological partition boundaries"},
      "method":{"source":"Immutable one-minute OHLC archive; Phase 6A signal definitions reconstructed independently",
        "chronological_partitions":"First 60% discovery; next 20% validation; final 20% untouched blind holdout",
        "boundary_rule":"Only evaluate timestamps where the longest 50-minute outcome remains inside the current partition",
        "deduplication":"First trigger retained per symbol/pattern/direction; 20-bar cooldown; no future information used",
        "horizons":"5/10/20/50 minutes are alternative outcomes for one event, not separate trades",
        "baseline":"Every eligible timestamp, same instrument/direction/partition/horizon; descriptive unconditional directional baseline",
        "compression":"Non-directional context flag attached to events; no standalone up/down compression signals",
        "statistics":"Descriptive sample sizes, positive-close rate, mean/median directional return, MFE/MAE, and event-minus-baseline deltas",
        "limitations":"Events and baseline timestamps remain serially dependent; baseline is not matched randomization; no costs/payouts/slippage; no p-values or profitability claim; multiple testing remains exploratory"},
      "self_test":tests,
      "summary":{"files_found":len(files),"symbols_processed":len(symbols),"file_errors":len(errors),
        "deduplicated_events":len(all_events),"event_summary_groups":len(all_event_summary),
        "baseline_groups":len(all_baseline),"comparison_rows":len(all_comparisons),
        "discovery_event_rows":sum(x["partition"]=="DISCOVERY" for x in all_events),
        "validation_event_rows":sum(x["partition"]=="VALIDATION" for x in all_events),
        "blind_holdout_evaluated_rows":0},
      "symbols":symbols,"errors":errors}
    with open(os.path.join(OUTPUT_ROOT,"phase6b_report.json"),"w",encoding="utf-8") as f:
        json.dump(report,f,indent=2)
    print(json.dumps(report["summary"],indent=2),flush=True)
    if errors: print("WARNING: inspect phase6b_report.json for file errors",flush=True)

if __name__=="__main__":
    main()
