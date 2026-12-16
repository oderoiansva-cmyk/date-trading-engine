#!/usr/bin/env python3
"""D.A.T.E. Phase 6C: dependence-aware robustness and candidate qualification.
READ ONLY: no network, authentication, trading, or archive modification.
The final 20% blind holdout is not evaluated or exported.
"""
import csv, hashlib, json, math, os, random, statistics
from collections import defaultdict
from datetime import datetime, timezone

ARCHIVE_ROOT = os.environ.get("DATE_ARCHIVE_ROOT", "../archive/data")
OUTPUT_ROOT = "reports/phase6c"
LOOKBACK = 20
HORIZONS = (5, 10, 20, 50)
DISCOVERY_FRACTION = 0.60
VALIDATION_FRACTION = 0.80
COOLDOWNS = (10, 20, 40, 60)
PRIMARY_COOLDOWN = 20
MIN_N = 30
BOOTSTRAP_REPS = 499
BLOCK_EVENTS = 5
ALPHA_DISCOVERY = 0.05
ALPHA_VALIDATION = 0.10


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


def classify(i, rows, ranges):
    _, o, h, l, c = rows[i]
    avg = sum(ranges[i-LOOKBACK:i]) / LOOKBACK
    span = h-l
    if avg <= 0 or span <= 0:
        return []
    body = c-o
    lower = min(o,c)-l
    upper = h-max(o,c)
    prior = rows[i-LOOKBACK:i]
    prior_high = max(x[2] for x in prior)
    prior_low = min(x[3] for x in prior)
    signals = []
    if span >= 1.8*avg and body != 0:
        signals.append(("RANGE_IMPULSE", 1 if body > 0 else -1))
    if c > prior_high:
        signals.append(("20_BAR_BREAKOUT", 1))
    elif c < prior_low:
        signals.append(("20_BAR_BREAKOUT", -1))
    if lower/span >= 0.60 and (c-l)/span >= 0.60:
        signals.append(("LOWER_WICK_REJECTION", 1))
    if upper/span >= 0.60 and (h-c)/span >= 0.60:
        signals.append(("UPPER_WICK_REJECTION", -1))
    return signals


def outcome(rows, i, horizon, direction):
    entry = rows[i][4]
    window = rows[i+1:i+horizon+1]
    close = window[-1][4]
    ret = direction*(close-entry)/entry*10000.0
    if direction == 1:
        mfe = (max(x[2] for x in window)-entry)/entry*10000.0
        mae = (min(x[3] for x in window)-entry)/entry*10000.0
    else:
        mfe = (entry-min(x[3] for x in window))/entry*10000.0
        mae = (entry-max(x[2] for x in window))/entry*10000.0
    return ret, mfe, mae


def percentile(values, q):
    vals = sorted(values)
    if not vals:
        return None
    pos = (len(vals)-1)*q
    lo = int(math.floor(pos)); hi = int(math.ceil(pos))
    if lo == hi:
        return vals[lo]
    return vals[lo] + (vals[hi]-vals[lo])*(pos-lo)


def block_bootstrap(values, key):
    """Circular moving-block bootstrap over chronological event order."""
    n = len(values)
    observed = statistics.fmean(values)
    if n < MIN_N:
        return None, None, None, None
    digest = hashlib.sha256("|".join(map(str,key)).encode()).digest()
    rng = random.Random(int.from_bytes(digest[:8], "big"))
    reps = []
    block = min(BLOCK_EVENTS, n)
    blocks_needed = math.ceil(n/block)
    for _ in range(BOOTSTRAP_REPS):
        sample = []
        for _b in range(blocks_needed):
            start = rng.randrange(n)
            for j in range(block):
                sample.append(values[(start+j) % n])
                if len(sample) == n:
                    break
            if len(sample) == n:
                break
        reps.append(statistics.fmean(sample))
    # Center bootstrap distribution at zero for a two-sided null test.
    null_deviations = [x-observed for x in reps]
    extreme = sum(abs(x) >= abs(observed) for x in null_deviations)
    p = (extreme+1)/(BOOTSTRAP_REPS+1)
    return observed, percentile(reps,0.025), percentile(reps,0.975), p


def bh_adjust(rows, p_field="bootstrap_p"):
    valid = [r for r in rows if r.get(p_field) is not None]
    valid.sort(key=lambda r: r[p_field])
    m = len(valid)
    running = 1.0
    for rank in range(m,0,-1):
        r = valid[rank-1]
        running = min(running, r[p_field]*m/rank)
        r["bh_q"] = min(1.0, running)
    for r in rows:
        if r.get(p_field) is None:
            r["bh_q"] = None


def write_csv(path, rows):
    if not rows:
        return
    with open(path,"w",newline="",encoding="utf-8") as f:
        fieldnames = list(dict.fromkeys(key for row in rows for key in row.keys()))
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="raise")
        writer.writeheader()
        writer.writerows(rows)


def main():
    os.makedirs(OUTPUT_ROOT, exist_ok=True)
    files = []
    for root, _, names in os.walk(ARCHIVE_ROOT):
        for name in names:
            if name.lower().endswith(".csv"):
                files.append(os.path.join(root,name))
    if not files:
        raise RuntimeError("No historical OHLC CSV files found under "+ARCHIVE_ROOT)

    events_by_group = defaultdict(list)
    baseline_by_group = defaultdict(list)
    symbols, errors = [], []
    for path in sorted(files):
        symbol = os.path.splitext(os.path.basename(path))[0]
        try:
            rows = load_rows(path)
            n = len(rows)
            if n < LOOKBACK+max(HORIZONS)+3:
                symbols.append({"symbol":symbol,"rows":n,"status":"INSUFFICIENT_HISTORY"})
                continue
            epochs = [r[0] for r in rows]
            ranges = [r[2]-r[3] for r in rows]
            c1 = int((n-1)*DISCOVERY_FRACTION)
            c2 = int((n-1)*VALIDATION_FRACTION)
            last_kept = {cd:{} for cd in COOLDOWNS}
            eligible = {"DISCOVERY":0,"VALIDATION":0}
            candidates = {cd:0 for cd in COOLDOWNS}
            kept = {cd:0 for cd in COOLDOWNS}
            for i in range(LOOKBACK,c2):
                # Cooldown clusters must not cross the discovery/validation boundary.
                # Reset before the first validation bar so discovery triggers cannot suppress validation events.
                if i == c1:
                    last_kept = {cd:{} for cd in COOLDOWNS}
                part = "DISCOVERY" if i<c1 else "VALIDATION"
                part_end = c1 if part=="DISCOVERY" else c2
                if i+max(HORIZONS) >= part_end:
                    continue
                if any(epochs[j]-epochs[j-1] != 60 for j in range(i-LOOKBACK+1,i+1)):
                    continue
                if any(epochs[j]-epochs[j-1] != 60 for j in range(i+1,i+max(HORIZONS)+1)):
                    continue
                eligible[part] += 1
                for direction,dname in ((1,"UP"),(-1,"DOWN")):
                    for h in HORIZONS:
                        baseline_by_group[(symbol,dname,h,part)].append(outcome(rows,i,h,direction)[0])
                signals = classify(i,rows,ranges)
                for pattern,direction in signals:
                    dname = "UP" if direction==1 else "DOWN"
                    for cd in COOLDOWNS:
                        candidates[cd] += 1
                        key_pd = (pattern,dname)
                        previous = last_kept[cd].get(key_pd)
                        if previous is not None and i-previous < cd:
                            continue
                        last_kept[cd][key_pd] = i
                        kept[cd] += 1
                        for h in HORIZONS:
                            ret,mfe,mae = outcome(rows,i,h,direction)
                            events_by_group[(symbol,pattern,dname,h,part,cd)].append(
                                {"event_epoch":epochs[i],"return_bps":ret,"mfe_bps":mfe,"mae_bps":mae})
            symbols.append({"symbol":symbol,"rows":n,"first_utc":iso(epochs[0]),"last_utc":iso(epochs[-1]),
                "span_days":round((epochs[-1]-epochs[0])/86400,4),"discovery_rows":c1,
                "validation_rows":c2-c1,"blind_holdout_reserved_rows":n-c2,
                "eligible_discovery_bars":eligible["DISCOVERY"],"eligible_validation_bars":eligible["VALIDATION"],
                "candidate_signals_per_cooldown":json.dumps(candidates,sort_keys=True),
                "kept_events_per_cooldown":json.dumps(kept,sort_keys=True),"status":"PROCESSED"})
        except Exception as exc:
            errors.append({"file":os.path.relpath(path,ARCHIVE_ROOT),"error":str(exc)})

    sensitivity = []
    primary = []
    for key, vals in sorted(events_by_group.items()):
        symbol,pattern,direction,h,part,cd = key
        rets = [v["return_bps"] for v in vals]
        row = {"symbol":symbol,"pattern":pattern,"direction":direction,"horizon_minutes":h,
            "partition":part,"cooldown_bars":cd,"event_n":len(vals),
            "positive_close_rate_pct":round(100*sum(x>0 for x in rets)/len(rets),3),
            "mean_return_bps":round(statistics.fmean(rets),6),
            "median_return_bps":round(statistics.median(rets),6),
            "mean_mfe_bps":round(statistics.fmean(v["mfe_bps"] for v in vals),6),
            "mean_mae_bps":round(statistics.fmean(v["mae_bps"] for v in vals),6),
            "inference":"DESCRIPTIVE_ONLY" if cd!=PRIMARY_COOLDOWN else "MOVING_BLOCK_BOOTSTRAP"}
        sensitivity.append(row)
        if cd == PRIMARY_COOLDOWN:
            mean,lo,hi,p = block_bootstrap(rets,key)
            row.update({"bootstrap_mean_bps":round(mean,6) if mean is not None else None,
                "bootstrap_ci95_low_bps":round(lo,6) if lo is not None else None,
                "bootstrap_ci95_high_bps":round(hi,6) if hi is not None else None,
                "bootstrap_p":p,"bootstrap_reps":BOOTSTRAP_REPS if p is not None else 0,
                "bootstrap_block_events":BLOCK_EVENTS if p is not None else None})
            primary.append(row)

    # Correct discovery and validation families separately. Holdout is never loaded into these tests.
    for part in ("DISCOVERY","VALIDATION"):
        family = [r for r in primary if r["partition"]==part]
        bh_adjust(family)

    # Descriptive comparison with the unconditional same-symbol/direction baseline.
    baseline_rows = []
    for row in primary:
        bkey=(row["symbol"],row["direction"],row["horizon_minutes"],row["partition"])
        bvals=baseline_by_group.get(bkey,[])
        baseline_mean=statistics.fmean(bvals) if bvals else None
        row["baseline_n"]=len(bvals)
        row["baseline_mean_return_bps"]=round(baseline_mean,6) if baseline_mean is not None else None
        row["event_minus_baseline_bps"]=round(row["mean_return_bps"]-baseline_mean,6) if baseline_mean is not None else None
        row["candidate_flag"] = "INSUFFICIENT_N"
        if row["event_n"]>=MIN_N and row["bh_q"] is not None:
            if row["partition"]=="DISCOVERY" and row["mean_return_bps"]>0 and row["bh_q"]<=ALPHA_DISCOVERY:
                row["candidate_flag"]="DISCOVERY_STATISTICAL_CANDIDATE"
            elif row["partition"]=="VALIDATION" and row["mean_return_bps"]>0 and row["bh_q"]<=ALPHA_VALIDATION:
                row["candidate_flag"]="VALIDATION_STATISTICAL_CANDIDATE"
            else:
                row["candidate_flag"]="NOT_QUALIFIED"
        baseline_rows.append({"symbol":row["symbol"],"pattern":row["pattern"],"direction":row["direction"],
            "horizon_minutes":row["horizon_minutes"],"partition":row["partition"],
            "event_n":row["event_n"],"baseline_n":len(bvals),"event_mean_return_bps":row["mean_return_bps"],
            "baseline_mean_return_bps":round(baseline_mean,6) if baseline_mean is not None else None,
            "event_minus_baseline_bps":row["event_minus_baseline_bps"],
            "note":"DESCRIPTIVE_ONLY; baseline includes event timestamps and is not an independent control"})

    lookup={(r["symbol"],r["pattern"],r["direction"],r["horizon_minutes"],r["partition"]):r for r in primary}
    stability=[]
    for r in primary:
        if r["partition"]!="DISCOVERY":
            continue
        v=lookup.get((r["symbol"],r["pattern"],r["direction"],r["horizon_minutes"],"VALIDATION"))
        if not v:
            continue
        stability.append({"symbol":r["symbol"],"pattern":r["pattern"],"direction":r["direction"],
            "horizon_minutes":r["horizon_minutes"],"discovery_n":r["event_n"],"validation_n":v["event_n"],
            "discovery_mean_bps":r["mean_return_bps"],"validation_mean_bps":v["mean_return_bps"],
            "discovery_bh_q":r["bh_q"],"validation_bh_q":v["bh_q"],
            "positive_mean_both_partitions":r["mean_return_bps"]>0 and v["mean_return_bps"]>0,
            "meets_predeclared_candidate_rule":r["candidate_flag"]=="DISCOVERY_STATISTICAL_CANDIDATE"
                and v["candidate_flag"]=="VALIDATION_STATISTICAL_CANDIDATE",
            "interpretation":"CHRONOLOGICAL_REPLICATION_CHECK_NOT_INDEPENDENT_CONFIRMATORY_SAMPLE"})

    write_csv(os.path.join(OUTPUT_ROOT,"phase6c_primary_bootstrap_results.csv"),primary)
    write_csv(os.path.join(OUTPUT_ROOT,"phase6c_cooldown_sensitivity.csv"),sensitivity)
    write_csv(os.path.join(OUTPUT_ROOT,"phase6c_baseline_comparison.csv"),baseline_rows)
    write_csv(os.path.join(OUTPUT_ROOT,"phase6c_chronological_stability.csv"),stability)
    write_csv(os.path.join(OUTPUT_ROOT,"phase6c_symbols.csv"),symbols)

    disc=[r for r in primary if r["partition"]=="DISCOVERY"]
    valid=[r for r in primary if r["partition"]=="VALIDATION"]
    qualified=[r for r in stability if r["meets_predeclared_candidate_rule"]]
    report={"engine":"D.A.T.E. Phase 6C Statistical Robustness and Candidate Qualification","version":"1.01",
      "generated_at_utc":datetime.now(timezone.utc).isoformat(),
      "safety":{"read_only":True,"authentication":False,"trading_operations":"NONE","external_transmission":False,
        "archive_modified":False,"blind_holdout":"SEALED_NOT_READ; final 20% is excluded from signals, outcomes, reports and tests"},
      "method":{"source":"Same immutable one-minute OHLC archive and Phase 6B pattern definitions",
        "partitions":"First 60% discovery; next 20% validation; final 20% sealed blind holdout",
        "primary_cooldown_bars":PRIMARY_COOLDOWN,"sensitivity_cooldowns_bars":list(COOLDOWNS),
        "outcomes":"5/10/20/50-minute directional close returns; horizons are alternative outcomes, not independent trades",
        "dependence_adjustment":"Circular moving-block bootstrap over chronological event-return sequence; block length 5 events; 499 replicates; two-sided test of mean directional return against zero",
        "multiplicity":"Benjamini-Hochberg false-discovery-rate adjustment applied separately to all primary-cooldown discovery and validation groups",
        "candidate_rule":{"minimum_events_per_partition":MIN_N,"discovery":"positive mean return and BH q <= 0.05",
          "validation":"positive mean return and BH q <= 0.10","replication":"both discovery and validation must meet their respective rule"},
        "cooldown_sensitivity":"10/40/60-bar results are descriptive only; they cannot replace the predeclared 20-bar primary result",
        "baseline":"Unconditional same-symbol/direction/partition/horizon mean; descriptive only, includes event timestamps and is not an independent control",
        "excursions":"Mean favourable and adverse excursion retained as descriptive path-quality measures",
        "limitations":"Bootstrap is event-sequence block resampling, not a full bar-level market simulator; five-event blocks are a conservative approximation for overlapping 50-minute labels but cannot eliminate all dependence; short archive duration, many hypotheses, regime drift, baseline overlap, and absent payout/cost/execution modelling prevent any profitability claim"},
      "summary":{"csv_files_found":len(files),"symbols_processed":len(symbols),"file_errors":len(errors),
        "primary_groups":len(primary),"discovery_groups":len(disc),"validation_groups":len(valid),
        "discovery_groups_n_ge_30":sum(r["event_n"]>=MIN_N for r in disc),
        "validation_groups_n_ge_30":sum(r["event_n"]>=MIN_N for r in valid),
        "discovery_bh_q_le_005_positive":sum(r["event_n"]>=MIN_N and r["mean_return_bps"]>0 and r["bh_q"] is not None and r["bh_q"]<=ALPHA_DISCOVERY for r in disc),
        "validation_bh_q_le_010_positive":sum(r["event_n"]>=MIN_N and r["mean_return_bps"]>0 and r["bh_q"] is not None and r["bh_q"]<=ALPHA_VALIDATION for r in valid),
        "matched_chronological_groups":len(stability),"fully_qualified_replicated_candidates":len(qualified),
        "blind_holdout_evaluated_rows":0},
      "errors":errors}
    with open(os.path.join(OUTPUT_ROOT,"phase6c_report.json"),"w",encoding="utf-8") as f:
        json.dump(report,f,indent=2)
    print(json.dumps(report["summary"],indent=2),flush=True)
    if errors:
        print("WARNING: inspect phase6c_report.json for file errors",flush=True)


if __name__=="__main__":
    main()
