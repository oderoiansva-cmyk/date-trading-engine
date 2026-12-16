#!/usr/bin/env python3
"""D.A.T.E. Phase 6D: pre-registered market-behaviour feature interactions.
READ ONLY: local historical OHLC only; no network, authentication, trading, or archive writes.
The final 20% blind holdout is not used for signals, outcomes, statistics, or reports.
"""
import csv, hashlib, json, math, os, random, statistics
from collections import defaultdict
from datetime import datetime, timezone

ARCHIVE_ROOT = os.environ.get("DATE_ARCHIVE_ROOT", "../archive/data")
OUTPUT_ROOT = "reports/phase6d"
LOOKBACK = 20
HORIZONS = (5, 10, 20, 50)
DISCOVERY_FRACTION = 0.60
VALIDATION_FRACTION = 0.80
PRIMARY_COOLDOWN = 20
MIN_N = 30
BOOTSTRAP_REPS = 499
BLOCK_EVENTS = 5
ALPHA_DISCOVERY = 0.05
ALPHA_VALIDATION = 0.10

# Frozen before execution. These five interactions are the complete hypothesis family.
RULES = (
    "TREND_EXPANSION",
    "TREND_BODY_CONTROL",
    "CHOP_REJECTION",
    "COMPRESSION_BREAKOUT",
    "EXPANSION_REJECTION",
)

def utc(epoch):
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
                o, h, l, c = (float(r[k]) for k in ("open", "high", "low", "close"))
                if e > 0 and all(math.isfinite(x) and x > 0 for x in (o,h,l,c)) and h >= max(o,c,l) and l <= min(o,c,h):
                    out.append((e,o,h,l,c))
            except (ValueError, TypeError, OverflowError):
                continue
    out.sort(key=lambda x: x[0])
    dedup, last = [], None
    for row in out:
        if row[0] != last:
            dedup.append(row)
            last = row[0]
    return dedup

def features(rows, i, ranges):
    e,o,h,l,c = rows[i]
    span = h-l
    avg20 = statistics.fmean(ranges[i-LOOKBACK:i])
    if span <= 0 or avg20 <= 0:
        return None
    close_path = [rows[j][4] for j in range(i-LOOKBACK, i+1)]
    path_length = sum(abs(close_path[k]-close_path[k-1]) for k in range(1,len(close_path)))
    efficiency = abs(c-close_path[0])/path_length if path_length > 0 else 0.0
    body_fraction = abs(c-o)/span
    close_location = (c-l)/span
    lower_wick = (min(o,c)-l)/span
    upper_wick = (h-max(o,c))/span
    compression = statistics.fmean(ranges[i-5:i])/avg20
    prior_high = max(rows[j][2] for j in range(i-LOOKBACK,i))
    prior_low = min(rows[j][3] for j in range(i-LOOKBACK,i))
    range_ratio = span/avg20
    return {
        "range_ratio":range_ratio, "efficiency_ratio":efficiency,
        "body_fraction":body_fraction, "close_location":close_location,
        "lower_wick_fraction":lower_wick, "upper_wick_fraction":upper_wick,
        "compression_ratio":compression, "prior_high":prior_high, "prior_low":prior_low,
        "body_direction":1 if c>o else (-1 if c<o else 0),
        "close":c,
    }

def classify(f):
    if f is None:
        return []
    out=[]
    d=f["body_direction"]
    if d and f["efficiency_ratio"] >= 0.35 and f["range_ratio"] >= 1.25:
        out.append(("TREND_EXPANSION",d))
    if f["body_fraction"] >= 0.65:
        if f["close_location"] >= 0.75 and d == 1 and f["efficiency_ratio"] >= 0.35:
            out.append(("TREND_BODY_CONTROL",1))
        elif f["close_location"] <= 0.25 and d == -1 and f["efficiency_ratio"] >= 0.35:
            out.append(("TREND_BODY_CONTROL",-1))
    if f["efficiency_ratio"] <= 0.20:
        if f["lower_wick_fraction"] >= 0.55 and f["close_location"] >= 0.60:
            out.append(("CHOP_REJECTION",1))
        if f["upper_wick_fraction"] >= 0.55 and f["close_location"] <= 0.40:
            out.append(("CHOP_REJECTION",-1))
    if f["compression_ratio"] <= 0.75:
        if f["close"] > f["prior_high"]:
            out.append(("COMPRESSION_BREAKOUT",1))
        elif f["close"] < f["prior_low"]:
            out.append(("COMPRESSION_BREAKOUT",-1))
    if f["range_ratio"] >= 1.50:
        if f["lower_wick_fraction"] >= 0.50 and f["close_location"] >= 0.65:
            out.append(("EXPANSION_REJECTION",1))
        if f["upper_wick_fraction"] >= 0.50 and f["close_location"] <= 0.35:
            out.append(("EXPANSION_REJECTION",-1))
    return out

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

def percentile(values,q):
    vals=sorted(values)
    if not vals: return None
    pos=(len(vals)-1)*q
    lo=int(math.floor(pos)); hi=int(math.ceil(pos))
    return vals[lo] if lo==hi else vals[lo]+(vals[hi]-vals[lo])*(pos-lo)

def block_bootstrap(values,key):
    n=len(values)
    if n<MIN_N: return None,None,None,None
    observed=statistics.fmean(values)
    digest=hashlib.sha256("|".join(map(str,key)).encode()).digest()
    rng=random.Random(int.from_bytes(digest[:8],"big"))
    reps=[]
    block=min(BLOCK_EVENTS,n)
    blocks_needed=math.ceil(n/block)
    for _ in range(BOOTSTRAP_REPS):
        sample=[]
        for _b in range(blocks_needed):
            start=rng.randrange(n)
            for j in range(block):
                sample.append(values[(start+j)%n])
                if len(sample)==n: break
            if len(sample)==n: break
        reps.append(statistics.fmean(sample))
    deviations=[x-observed for x in reps]
    extreme=sum(abs(x)>=abs(observed) for x in deviations)
    p=(extreme+1)/(BOOTSTRAP_REPS+1)
    return observed,percentile(reps,.025),percentile(reps,.975),p

def bh_adjust(rows):
    valid=[r for r in rows if r.get("bootstrap_p") is not None]
    valid.sort(key=lambda r:r["bootstrap_p"])
    m=len(valid); running=1.0
    for rank in range(m,0,-1):
        r=valid[rank-1]
        running=min(running,r["bootstrap_p"]*m/rank)
        r["bh_q"]=min(1.0,running)
    for r in rows:
        if r.get("bootstrap_p") is None: r["bh_q"]=None

def write_csv(path,rows):
    if not rows: return
    fields=list(dict.fromkeys(k for row in rows for k in row))
    with open(path,"w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=fields)
        w.writeheader(); w.writerows(rows)

def self_test():
    flat=[(1700000000+i*60,100.0,100.1,99.9,100.0) for i in range(400)]
    rs=[r[2]-r[3] for r in flat]
    assert classify(features(flat,25,rs)) == []
    rising=[]
    for i in range(400):
        p=100+i*.02
        rising.append((1700000000+i*60,p,p+.03,p-.01,p+.02))
    rr=[r[2]-r[3] for r in rising]
    f=features(rising,100,rr)
    assert f is not None and 0 <= f["efficiency_ratio"] <= 1
    assert all(rule in RULES for rule,_ in classify(f))
    ret,mfe,mae=outcome(rising,100,5,1)
    assert ret>0 and mfe>0 and mae<0
    assert len(RULES)==5 and len(set(RULES))==5
    return {"status":"PASS","checks":5}

def main():
    os.makedirs(OUTPUT_ROOT,exist_ok=True)
    test=self_test()
    files=[]
    for root,_,names in os.walk(ARCHIVE_ROOT):
        for name in names:
            if name.lower().endswith(".csv"):
                files.append(os.path.join(root,name))
    if not files: raise RuntimeError("No historical OHLC CSV files found under "+ARCHIVE_ROOT)

    event_groups=defaultdict(list)
    baseline=defaultdict(list)
    event_audit=[]
    symbols=[]; errors=[]
    for path in sorted(files):
        symbol=os.path.splitext(os.path.basename(path))[0]
        try:
            rows=load_rows(path); n=len(rows)
            if n < LOOKBACK+max(HORIZONS)+3:
                symbols.append({"symbol":symbol,"rows":n,"status":"INSUFFICIENT_HISTORY"})
                continue
            epochs=[r[0] for r in rows]
            ranges=[r[2]-r[3] for r in rows]
            c1=int((n-1)*DISCOVERY_FRACTION)
            c2=int((n-1)*VALIDATION_FRACTION)
            last_kept={}
            eligible={"DISCOVERY":0,"VALIDATION":0}
            counts=defaultdict(int)
            for i in range(LOOKBACK,c2):
                if i==c1:
                    last_kept={}
                part="DISCOVERY" if i<c1 else "VALIDATION"
                part_end=c1 if part=="DISCOVERY" else c2
                if i+max(HORIZONS)>=part_end:
                    continue
                if any(epochs[j]-epochs[j-1]!=60 for j in range(i-LOOKBACK+1,i+1)):
                    continue
                if any(epochs[j]-epochs[j-1]!=60 for j in range(i+1,i+max(HORIZONS)+1)):
                    continue
                eligible[part]+=1
                f=features(rows,i,ranges)
                signals=classify(f)
                # Unconditional directional baselines at all eligible timestamps.
                for direction,dname in ((1,"UP"),(-1,"DOWN")):
                    for h in HORIZONS:
                        baseline[(symbol,dname,h,part)].append(outcome(rows,i,h,direction)[0])
                for rule,direction in signals:
                    dname="UP" if direction==1 else "DOWN"
                    key=(rule,dname)
                    previous=last_kept.get(key)
                    if previous is not None and i-previous<PRIMARY_COOLDOWN:
                        continue
                    last_kept[key]=i
                    counts[(part,rule,dname)]+=1
                    row={"symbol":symbol,"rule":rule,"direction":dname,"event_epoch":epochs[i],
                         "event_utc":utc(epochs[i]),"partition":part,
                         "range_ratio":round(f["range_ratio"],5),
                         "efficiency_ratio":round(f["efficiency_ratio"],5),
                         "body_fraction":round(f["body_fraction"],5),
                         "close_location":round(f["close_location"],5),
                         "lower_wick_fraction":round(f["lower_wick_fraction"],5),
                         "upper_wick_fraction":round(f["upper_wick_fraction"],5),
                         "compression_ratio":round(f["compression_ratio"],5)}
                    event_audit.append(row)
                    for h in HORIZONS:
                        ret,mfe,mae=outcome(rows,i,h,direction)
                        event_groups[(symbol,rule,dname,h,part)].append(
                            {"event_epoch":epochs[i],"return_bps":ret,"mfe_bps":mfe,"mae_bps":mae})
            symbols.append({"symbol":symbol,"rows":n,"first_utc":utc(epochs[0]),"last_utc":utc(epochs[-1]),
                "span_days":round((epochs[-1]-epochs[0])/86400,4),
                "discovery_rows":c1,"validation_rows":c2-c1,"blind_holdout_reserved_rows":n-c2,
                "eligible_discovery_bars":eligible["DISCOVERY"],"eligible_validation_bars":eligible["VALIDATION"],
                "selected_events_by_rule_partition":json.dumps({f"{p}|{r}|{d}":v for (p,r,d),v in sorted(counts.items())},sort_keys=True),
                "status":"PROCESSED"})
        except Exception as exc:
            errors.append({"file":os.path.relpath(path,ARCHIVE_ROOT),"error":str(exc)})

    primary=[]
    for key,vals in sorted(event_groups.items()):
        symbol,rule,direction,h,part=key
        rets=[x["return_bps"] for x in vals]
        row={"symbol":symbol,"rule":rule,"direction":direction,"horizon_minutes":h,
             "partition":part,"event_n":len(vals),
             "positive_close_rate_pct":round(100*sum(x>0 for x in rets)/len(rets),3),
             "mean_return_bps":round(statistics.fmean(rets),6),
             "median_return_bps":round(statistics.median(rets),6),
             "mean_mfe_bps":round(statistics.fmean(x["mfe_bps"] for x in vals),6),
             "mean_mae_bps":round(statistics.fmean(x["mae_bps"] for x in vals),6)}
        mean,lo,hi,p=block_bootstrap(rets,key)
        row.update({"bootstrap_mean_bps":round(mean,6) if mean is not None else None,
            "bootstrap_ci95_low_bps":round(lo,6) if lo is not None else None,
            "bootstrap_ci95_high_bps":round(hi,6) if hi is not None else None,
            "bootstrap_p":p,"bootstrap_reps":BOOTSTRAP_REPS if p is not None else 0,
            "bootstrap_block_events":BLOCK_EVENTS if p is not None else None,
            "bh_q":None,"candidate_flag":"INSUFFICIENT_N" if len(vals)<MIN_N else "NOT_QUALIFIED"})
        primary.append(row)

    for part in ("DISCOVERY","VALIDATION"):
        bh_adjust([r for r in primary if r["partition"]==part])

    for r in primary:
        bkey=(r["symbol"],r["direction"],r["horizon_minutes"],r["partition"])
        bvals=baseline.get(bkey,[])
        bmean=statistics.fmean(bvals) if bvals else None
        r["baseline_n"]=len(bvals)
        r["baseline_mean_return_bps"]=round(bmean,6) if bmean is not None else None
        r["event_minus_baseline_bps"]=round(r["mean_return_bps"]-bmean,6) if bmean is not None else None
        if r["event_n"]>=MIN_N and r["bh_q"] is not None:
            if r["partition"]=="DISCOVERY" and r["mean_return_bps"]>0 and r["bh_q"]<=ALPHA_DISCOVERY:
                r["candidate_flag"]="DISCOVERY_STATISTICAL_CANDIDATE"
            elif r["partition"]=="VALIDATION" and r["mean_return_bps"]>0 and r["bh_q"]<=ALPHA_VALIDATION:
                r["candidate_flag"]="VALIDATION_STATISTICAL_CANDIDATE"
            else:
                r["candidate_flag"]="NOT_QUALIFIED"

    lookup={(r["symbol"],r["rule"],r["direction"],r["horizon_minutes"],r["partition"]):r for r in primary}
    stability=[]
    for r in primary:
        if r["partition"]!="DISCOVERY": continue
        v=lookup.get((r["symbol"],r["rule"],r["direction"],r["horizon_minutes"],"VALIDATION"))
        if not v: continue
        stability.append({"symbol":r["symbol"],"rule":r["rule"],"direction":r["direction"],
            "horizon_minutes":r["horizon_minutes"],"discovery_n":r["event_n"],"validation_n":v["event_n"],
            "discovery_mean_bps":r["mean_return_bps"],"validation_mean_bps":v["mean_return_bps"],
            "discovery_bh_q":r["bh_q"],"validation_bh_q":v["bh_q"],
            "positive_mean_both_partitions":r["mean_return_bps"]>0 and v["mean_return_bps"]>0,
            "fully_qualified_replication":r["candidate_flag"]=="DISCOVERY_STATISTICAL_CANDIDATE"
                and v["candidate_flag"]=="VALIDATION_STATISTICAL_CANDIDATE"})

    write_csv(os.path.join(OUTPUT_ROOT,"phase6d_primary_results.csv"),primary)
    write_csv(os.path.join(OUTPUT_ROOT,"phase6d_event_audit.csv"),event_audit)
    write_csv(os.path.join(OUTPUT_ROOT,"phase6d_chronological_stability.csv"),stability)
    write_csv(os.path.join(OUTPUT_ROOT,"phase6d_symbols.csv"),symbols)
    disc=[r for r in primary if r["partition"]=="DISCOVERY"]
    valid=[r for r in primary if r["partition"]=="VALIDATION"]
    report={"engine":"D.A.T.E. Phase 6D Market Behaviour Feature Interaction Discovery","version":"1.00",
      "generated_at_utc":datetime.now(timezone.utc).isoformat(),
      "safety":{"read_only":True,"authentication":False,"trading_operations":"NONE",
        "external_transmission":False,"archive_modified":False,
        "blind_holdout":"SEALED_NOT_READ; final 20% excluded from features, events, outcomes, reports and tests"},
      "method":{"source":"Same immutable one-minute OHLC archive; no external data",
        "partitions":"First 60% discovery; next 20% validation; final 20% sealed blind holdout",
        "features":"20-bar efficiency ratio, current range / prior 20-bar mean range, candle body fraction, close location, upper/lower wick fractions, prior 5-bar compression / prior 20-bar mean range, prior 20-bar breakout levels",
        "pre_registered_rules":{
          "TREND_EXPANSION":"Efficiency ratio >= 0.35 AND current range ratio >= 1.25; direction follows candle body",
          "TREND_BODY_CONTROL":"Efficiency ratio >= 0.35 AND body fraction >= 0.65 AND close location >= 0.75 (UP) or <= 0.25 (DOWN)",
          "CHOP_REJECTION":"Efficiency ratio <= 0.20 AND lower wick fraction >= 0.55 with close location >= 0.60 (UP), or upper wick fraction >= 0.55 with close location <= 0.40 (DOWN)",
          "COMPRESSION_BREAKOUT":"Prior 5-bar mean range / prior 20-bar mean range <= 0.75 AND close breaks prior 20-bar high/low",
          "EXPANSION_REJECTION":"Current range ratio >= 1.50 AND lower/upper wick fraction >= 0.50 AND close location >= 0.65 (UP) or <= 0.35 (DOWN)"},
        "hypothesis_family":"Exactly five frozen interaction rules; no threshold search or post-hoc rule generation",
        "event_selection":"First qualifying event per symbol/rule/direction; 20-bar cooldown; cooldown resets at discovery/validation boundary",
        "outcomes":"5/10/20/50-minute directional close returns; horizons are alternative outcomes, not independent trades",
        "inference":"Circular moving-block bootstrap over chronological event-return sequence; block length 5 events; 499 replications; two-sided test of mean directional return against zero; Benjamini-Hochberg FDR separately within discovery and validation primary families",
        "candidate_rule":{"minimum_events_per_partition":MIN_N,"discovery":"positive mean and BH q <= 0.05",
          "validation":"positive mean and BH q <= 0.10","replication":"both partitions must qualify"},
        "baseline":"Unconditional same-symbol/direction/partition/horizon mean; descriptive only and includes event timestamps",
        "limitations":"Short archive duration and many symbol/rule/horizon tests limit power; event-sequence bootstrap is not a full bar-level simulator; baseline is not independent; no payout, contract cost, execution, or slippage model; no profitability claim"},
      "self_test":test,
      "summary":{"csv_files_found":len(files),"symbols_processed":len(symbols),"file_errors":len(errors),
        "primary_groups":len(primary),"discovery_groups":len(disc),"validation_groups":len(valid),
        "discovery_groups_n_ge_30":sum(r["event_n"]>=MIN_N for r in disc),
        "validation_groups_n_ge_30":sum(r["event_n"]>=MIN_N for r in valid),
        "discovery_positive_bh_q_le_005":sum(r["event_n"]>=MIN_N and r["mean_return_bps"]>0 and r["bh_q"] is not None and r["bh_q"]<=ALPHA_DISCOVERY for r in disc),
        "validation_positive_bh_q_le_010":sum(r["event_n"]>=MIN_N and r["mean_return_bps"]>0 and r["bh_q"] is not None and r["bh_q"]<=ALPHA_VALIDATION for r in valid),
        "matched_chronological_groups":len(stability),
        "fully_qualified_replicated_candidates":sum(x["fully_qualified_replication"] for x in stability),
        "blind_holdout_evaluated_rows":0},"errors":errors}
    with open(os.path.join(OUTPUT_ROOT,"phase6d_report.json"),"w",encoding="utf-8") as f:
        json.dump(report,f,indent=2)
    print(json.dumps(report["summary"],indent=2),flush=True)
    if errors: print("WARNING: inspect phase6d_report.json for file errors",flush=True)

if __name__=="__main__":
    main()
