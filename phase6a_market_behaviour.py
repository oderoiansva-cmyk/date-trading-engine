#!/usr/bin/env python3
"""D.A.T.E. Phase 6A: read-only historical candle behaviour discovery.
No network access, authentication, order placement, or archive modification.
"""
import csv, json, math, os, statistics
from collections import defaultdict
from datetime import datetime, timezone

ARCHIVE_ROOT = os.environ.get("DATE_ARCHIVE_ROOT", "../archive/data")
OUTPUT_ROOT = "reports/phase6a"
HORIZONS = (5, 10, 20, 50)
LOOKBACK = 20
TRAIN_END = 0.60
VALIDATION_END = 0.80
MIN_GROUP_EVENTS = 20  # descriptive threshold only; not proof of an edge


def utc(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def load_symbol(path):
    rows = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        required = {"epoch", "open", "high", "low", "close"}
        if not reader.fieldnames or not required.issubset(set(reader.fieldnames)):
            raise ValueError(f"Unexpected candle schema: {path}")
        for line, r in enumerate(reader, 2):
            try:
                e = int(float(r["epoch"]))
                o, h, l, c = (float(r[k]) for k in ("open", "high", "low", "close"))
                if e <= 0 or not all(math.isfinite(x) and x > 0 for x in (o,h,l,c)):
                    continue
                if h < max(o,c,l) or l > min(o,c,h):
                    continue
                rows.append((e,o,h,l,c))
            except (TypeError, ValueError, OverflowError):
                continue
    rows.sort(key=lambda x: x[0])
    dedup = []
    seen = set()
    for row in rows:
        if row[0] not in seen:
            dedup.append(row); seen.add(row[0])
    return dedup


def make_events(symbol, rows):
    n = len(rows)
    if n < LOOKBACK + max(HORIZONS) + 2:
        return [], {"symbol":symbol,"rows":n,"status":"INSUFFICIENT_HISTORY"}
    epochs = [r[0] for r in rows]
    ranges = [r[2]-r[3] for r in rows]
    cut1_index = int((n-1)*TRAIN_END)
    cut2_index = int((n-1)*VALIDATION_END)
    cut1, cut2 = epochs[cut1_index], epochs[cut2_index]
    events = []
    gap_bars = sum(1 for i in range(1,n) if epochs[i]-epochs[i-1] != 60)

    # Final 20% is deliberately not evaluated or exported.
    for i in range(LOOKBACK, cut2_index):
        partition = "DISCOVERY" if i < cut1_index else "VALIDATION"
        partition_end_index = cut1_index if partition == "DISCOVERY" else cut2_index
        # Feature lookback may not cross a missing minute.
        if any(epochs[j]-epochs[j-1] != 60 for j in range(i-LOOKBACK+1, i+1)):
            continue
        e,o,h,l,c = rows[i]
        prior_ranges = ranges[i-LOOKBACK:i]
        avg_range = sum(prior_ranges)/LOOKBACK
        candle_range = h-l
        if avg_range <= 0 or candle_range <= 0:
            continue
        body = c-o
        lower_wick = min(o,c)-l
        upper_wick = h-max(o,c)
        prior_high = max(r[2] for r in rows[i-LOOKBACK:i])
        prior_low = min(r[3] for r in rows[i-LOOKBACK:i])
        recent5 = sum(ranges[i-5:i])/5
        compression = recent5/avg_range
        candidates = []
        if candle_range >= 1.8*avg_range and body != 0:
            candidates.append(("RANGE_IMPULSE", 1 if body>0 else -1))
        if c > prior_high:
            candidates.append(("20_BAR_BREAKOUT", 1))
        elif c < prior_low:
            candidates.append(("20_BAR_BREAKOUT", -1))
        if lower_wick/candle_range >= 0.60 and (c-l)/candle_range >= 0.60:
            candidates.append(("LOWER_WICK_REJECTION", 1))
        if upper_wick/candle_range >= 0.60 and (h-c)/candle_range >= 0.60:
            candidates.append(("UPPER_WICK_REJECTION", -1))
        if compression <= 0.65:
            candidates.extend([("RANGE_COMPRESSION_CONTEXT",1),("RANGE_COMPRESSION_CONTEXT",-1)])
        for pattern,direction in candidates:
            for horizon in HORIZONS:
                # Purge any outcome whose forward window reaches the next partition.
                if i + horizon >= partition_end_index:
                    continue
                if any(epochs[j]-epochs[j-1] != 60 for j in range(i+1, i+horizon+1)):
                    continue
                window = rows[i+1:i+horizon+1]
                end_close = window[-1][4]
                signed_return = direction*(end_close-c)/c*10000.0
                if direction == 1:
                    mfe = (max(x[2] for x in window)-c)/c*10000.0
                    mae = (min(x[3] for x in window)-c)/c*10000.0
                else:
                    mfe = (c-min(x[3] for x in window))/c*10000.0
                    mae = (c-max(x[2] for x in window))/c*10000.0
                events.append({
                    "symbol":symbol,"pattern":pattern,"direction":"UP" if direction==1 else "DOWN",
                    "event_epoch":e,"event_utc":utc(e),"horizon_minutes":horizon,
                    "partition":partition,"entry_close":round(c,8),"future_close":round(end_close,8),
                    "signed_return_bps":round(signed_return,5),"favourable_excursion_bps":round(mfe,5),
                    "adverse_excursion_bps":round(mae,5),"favourable_close":signed_return>0
                })
    meta = {"symbol":symbol,"rows":n,"first_utc":utc(epochs[0]),"last_utc":utc(epochs[-1]),
            "span_days":round((epochs[-1]-epochs[0])/86400,4),"non_60s_intervals":gap_bars,
            "usable_events":len(events),"partition_boundaries_utc":{"discovery_end":utc(cut1),"validation_end":utc(cut2),"blind_holdout_start":utc(cut2)},
            "blind_holdout_rows_reserved":n-cut2_index,"status":"PROCESSED"}
    return events, meta

def summarize(events):
    groups = defaultdict(list)
    for x in events:
        groups[(x["symbol"],x["pattern"],x["direction"],x["horizon_minutes"],x["partition"])].append(x)
    out=[]
    for key, vals in sorted(groups.items()):
        returns=[v["signed_return_bps"] for v in vals]
        wins=sum(v["favourable_close"] for v in vals)
        out.append({"symbol":key[0],"pattern":key[1],"direction":key[2],"horizon_minutes":key[3],"partition":key[4],
                    "events":len(vals),"positive_close_count":wins,"negative_or_flat_count":len(vals)-wins,
                    "positive_close_rate_pct":round(100*wins/len(vals),3),"mean_signed_return_bps":round(statistics.fmean(returns),5),
                    "median_signed_return_bps":round(statistics.median(returns),5),
                    "mean_favourable_excursion_bps":round(statistics.fmean(v["favourable_excursion_bps"] for v in vals),5),
                    "mean_adverse_excursion_bps":round(statistics.fmean(v["adverse_excursion_bps"] for v in vals),5),
                    "sample_flag":"DESCRIPTIVE_ONLY" if len(vals)<MIN_GROUP_EVENTS else "MEETS_DESCRIPTIVE_COUNT"})
    return out


def main():
    os.makedirs(OUTPUT_ROOT,exist_ok=True)
    files=[]
    for root,_,names in os.walk(ARCHIVE_ROOT):
        for name in names:
            if name.lower().endswith(".csv"):
                files.append(os.path.join(root,name))
    all_events=[]; symbol_meta=[]; errors=[]
    for path in sorted(files):
        symbol=os.path.splitext(os.path.basename(path))[0]
        try:
            rows=load_symbol(path)
            events,meta=make_events(symbol,rows)
            meta["source_file"]=os.path.relpath(path,ARCHIVE_ROOT).replace(os.sep,"/")
            symbol_meta.append(meta); all_events.extend(events)
        except Exception as exc:
            errors.append({"file":os.path.relpath(path,ARCHIVE_ROOT),"error":str(exc)})
    summary=summarize(all_events)
    event_path=os.path.join(OUTPUT_ROOT,"phase6a_events.csv")
    summary_path=os.path.join(OUTPUT_ROOT,"phase6a_summary.csv")
    symbols_path=os.path.join(OUTPUT_ROOT,"phase6a_symbols.csv")
    def write_csv(path,rows):
        if not rows: return
        with open(path,"w",newline="",encoding="utf-8") as f:
            w=csv.DictWriter(f,fieldnames=list(rows[0].keys()));w.writeheader();w.writerows(rows)
    write_csv(event_path,all_events);write_csv(summary_path,summary);write_csv(symbols_path,symbol_meta)
    report={"engine":"D.A.T.E. Phase 6A Historical Market Behaviour Discovery","version":"1.00",
            "generated_at_utc":datetime.now(timezone.utc).isoformat(),"read_only":True,"authenticated":False,
            "trading_enabled":False,"external_transmission":False,"archive_root":ARCHIVE_ROOT,
            "method":{"bar_interval_seconds":60,"lookback_bars":LOOKBACK,"forward_horizons_minutes":list(HORIZONS),
                      "chronological_partitions":"first 60% DISCOVERY; next 20% VALIDATION; final 20% BLIND_HOLDOUT (not evaluated or exported)",
                      "boundary_purge":"Forward labels crossing a partition boundary are discarded; validation labels cannot enter blind holdout",
                      "patterns":["RANGE_IMPULSE","20_BAR_BREAKOUT","LOWER_WICK_REJECTION","UPPER_WICK_REJECTION","RANGE_COMPRESSION_CONTEXT"],
                      "gap_handling":"Discard event if its 20-bar lookback or any forward horizon crosses a missing one-minute candle",
                      "returns":"Directional close-to-close return in basis points; MFE/MAE use subsequent candle highs/lows",
                      "warning":"Exploratory event study only. No strategy optimization, profitability claim, or trade instruction. BLIND_HOLDOUT must remain untouched until hypotheses are frozen."},
            "summary":{"files_found":len(files),"symbols_processed":len(symbol_meta),"symbols_with_errors":len(errors),
                       "event_horizon_rows":len(all_events),"summary_groups":len(summary),
                       "discovery_rows":sum(x["partition"]=="DISCOVERY" for x in all_events),
                       "validation_rows":sum(x["partition"]=="VALIDATION" for x in all_events),
                       "blind_holdout_evaluated_rows":0,"blind_holdout_policy":"RESERVED_NOT_EVALUATED"},
            "symbols":symbol_meta,"errors":errors}
    with open(os.path.join(OUTPUT_ROOT,"phase6a_report.json"),"w",encoding="utf-8") as f:json.dump(report,f,indent=2)
    print(json.dumps(report["summary"],indent=2),flush=True)
    if not files: raise RuntimeError(f"No candle CSV files found under {ARCHIVE_ROOT}")
    if errors: print(f"WARNING: {len(errors)} file(s) failed; inspect phase6a_report.json",flush=True)

if __name__=="__main__": main()
