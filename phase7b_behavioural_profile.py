#!/usr/bin/env python3
"""D.A.T.E. Phase 7B — descriptive behavioural profiles for the 47 clean instruments.

Exploratory statistics only. Reads the frozen D.1 80% prefixes from the
D.1-pinned research-data commit. Does not generate trade signals or P/L.
"""
from __future__ import annotations
import csv, hashlib, json, math, os, statistics
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parent
INPUT=Path(os.environ.get("PHASE7B_INPUT","input/phase6f_d1"))
ARCHIVE=Path(os.environ.get("PHASE7B_ARCHIVE","research-data"))
OUT=Path(os.environ.get("PHASE7B_OUTPUT","reports/phase7b"))
OUT.mkdir(parents=True,exist_ok=True)

def q(values,p):
    a=sorted(values)
    if not a:return None
    pos=(len(a)-1)*p; lo=int(pos); hi=min(lo+1,len(a)-1)
    return a[lo]+(a[hi]-a[lo])*(pos-lo)

def corr_lag1(x):
    if len(x)<3:return None
    a=x[:-1]; b=x[1:]
    ma=statistics.mean(a); mb=statistics.mean(b)
    va=sum((v-ma)**2 for v in a); vb=sum((v-mb)**2 for v in b)
    if va<=0 or vb<=0:return None
    return sum((u-ma)*(v-mb) for u,v in zip(a,b))/math.sqrt(va*vb)

def fam(s):
    for p in ("1HZ","BOOM","CRASH","JD","RB","RDB","R_","stpRNG"):
        if s.startswith(p):return p
    return "OTHER"

files=list(INPUT.rglob("phase6f_symbol_collection_plan.csv"))
if not files: raise FileNotFoundError("D.1 inventory CSV not found")
with files[0].open(newline="",encoding="utf-8-sig") as f: inv=list(csv.DictReader(f))
eligible=[]
for r in inv:
    if (float(r["exact_60s_interval_pct"])==100.0 and int(r["invalid_prefix_rows"])==0
        and int(r["duplicate_prefix_timestamps"])==0 and int(r["out_of_order_prefix_rows"])==0
        and int(r["gap_intervals_over_60s"])==0 and int(r["estimated_missing_minutes_inside_prefix"])==0):
        eligible.append(r)
if len(eligible)!=47: raise SystemExit(f"Expected 47 continuity-qualified instruments; found {len(eligible)}")

profiles=[]
for r in eligible:
    s=r["symbol"]; path=ARCHIVE/"data"/"2026-12"/f"{s}.csv"
    if not path.is_file(): raise FileNotFoundError(f"Missing pinned archive file: {path}")
    h=hashlib.sha256(path.read_bytes()).hexdigest()
    expected=json.loads(r["source_sha256"])[0]
    if h!=expected: raise ValueError(f"Baseline SHA-256 mismatch for {s}")
    limit=int(r["prefix_records_analysed"])
    bars=[]
    with path.open(newline="",encoding="utf-8-sig") as f:
        rd=csv.DictReader(f)
        required={"epoch","open","high","low","close"}
        if not required.issubset(set(rd.fieldnames or [])): raise ValueError(f"{s}: missing OHLC columns")
        for i,row in enumerate(rd):
            if i>=limit:break
            bars.append((int(float(row["epoch"])),float(row["open"]),float(row["high"]),float(row["low"]),float(row["close"])))
    if len(bars)!=limit: raise ValueError(f"{s}: expected {limit} prefix rows, read {len(bars)}")
    bars.sort(key=lambda x:x[0])
    returns=[]; ranges=[]; body_eff=[]; close_loc=[]
    for i in range(1,len(bars)):
        prev=bars[i-1][4]; _,o,hi,lo,c=bars[i]
        if prev<=0:continue
        returns.append((c/prev-1.0)*100.0)
        ranges.append((hi-lo)/prev*100.0)
        span=hi-lo
        if span>0:
            body_eff.append(abs(c-o)/span)
            close_loc.append((c-lo)/span)
    signs=[1 if x>0 else -1 if x<0 else 0 for x in returns]
    nonzero=[x for x in signs if x]
    same=sum(1 for a,b in zip(signs,signs[1:]) if a and b and a==b)
    pairs=sum(1 for a,b in zip(signs,signs[1:]) if a and b)
    absr=[abs(x) for x in returns]
    pos=sum(1 for x in returns if x>0); neg=sum(1 for x in returns if x<0); zero=len(returns)-pos-neg
    max_run=run=0; last=0
    for z in signs:
        if z and z==last:run+=1
        elif z:run=1
        else:run=0
        max_run=max(max_run,run); last=z
    median_abs=statistics.median(absr) if absr else None\n    p95=q(absr,.95); p99=q(absr,.99)
    profiles.append({
        "symbol":s,"family":fam(s),"prefix_rows":len(bars),"span_days":float(r["prefix_span_days"]),
        "returns_n":len(returns),"positive_return_pct":100*pos/max(1,len(returns)),
        "negative_return_pct":100*neg/max(1,len(returns)),"zero_return_pct":100*zero/max(1,len(returns)),
        "sign_persistence_pct":100*same/max(1,pairs),
        "return_autocorr_lag1":corr_lag1(returns),"absolute_return_autocorr_lag1":corr_lag1(absr),
        "abs_return_median_pct":median_abs,
        "abs_return_p95_pct":p95,"abs_return_p99_pct":p99,"abs_return_max_pct":max(absr) if absr else None,
        "range_median_pct":statistics.median(ranges) if ranges else None,
        "range_p95_pct":q(ranges,.95),"body_efficiency_median":statistics.median(body_eff) if body_eff else None,
        "close_location_median":statistics.median(close_loc) if close_loc else None,
        "max_same_direction_run":max_run,
        "large_move_count_over_2x_median_abs_return":sum(1 for x in absr if median_abs is not None and x>2*median_abs),
        "interpretation":"Descriptive exploration only; no trading edge, expectancy, or profitability tested."
    })

profiles.sort(key=lambda x:(x["family"],x["symbol"]))
families=defaultdict(list)
for p in profiles:families[p["family"]].append(p)
summary_rows=[]
for family,items in sorted(families.items()):
    def med(k):
        v=[x[k] for x in items if x[k] is not None]
        return statistics.median(v) if v else None
    summary_rows.append({"family":family,"instrument_count":len(items),"median_abs_return_p95_pct":med("abs_return_p95_pct"),
        "median_return_autocorr_lag1":med("return_autocorr_lag1"),
        "median_absolute_return_autocorr_lag1":med("absolute_return_autocorr_lag1"),
        "median_sign_persistence_pct":med("sign_persistence_pct"),
        "median_range_p95_pct":med("range_p95_pct")})
fields=list(profiles[0])
with (OUT/"phase7b_instrument_behaviour_profiles.csv").open("w",newline="",encoding="utf-8") as f:
    w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(profiles)
with (OUT/"phase7b_family_summary.csv").open("w",newline="",encoding="utf-8") as f:
    w=csv.DictWriter(f,fieldnames=list(summary_rows[0]));w.writeheader();w.writerows(summary_rows)
report={"project":"D.A.T.E.","phase":"7B — 47-Instrument Descriptive Behavioural Profile",
 "generated_utc":datetime.now(timezone.utc).isoformat(),"instruments_profiled":len(profiles),
 "families_profiled":len(summary_rows),"prefix_rows_total":sum(x["prefix_rows"] for x in profiles),
 "median_prefix_span_days":statistics.median(x["span_days"] for x in profiles),
 "archive_commit":"780a3b43f4b05618d14bbd33e510fd55adcc221b",
 "analysis_scope":"Only D.1 analysed prefix rows; final 20% never read.",
 "statistics":["return distribution","range distribution","lag-1 return autocorrelation","lag-1 absolute-return autocorrelation","directional persistence","candle body efficiency","close location","same-direction run length"],
 "limitations":["Approximately 6.19 days of history per instrument is exploratory, not sufficient for robust edge validation.",
 "No transaction costs, execution, P/L, strategy parameters, or live conditions tested.",
 "47 simultaneous comparisons create multiple-testing risk; all findings require independent confirmation."],
 "safety":{"read_only":True,"trading_operations":"NONE","external_transmission":False,"archive_modified":False,"holdout_modified":False},
 "deployment_status":"NOT_AUTHORIZED"}
(OUT/"phase7b_summary.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
print(json.dumps(report,indent=2))
