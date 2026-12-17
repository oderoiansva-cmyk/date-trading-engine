#!/usr/bin/env python3
"""D.A.T.E. Phase 7D — exploratory event-study scan on eight family representatives.

Read-only, descriptive hypothesis generation only. Uses the frozen D.1
chronological prefix (first 80% of each source archive); never reads the
reserved final 20%. No trade execution, no parameter optimization, no P/L.
"""
import csv, hashlib, json, math, os, statistics
from datetime import datetime, timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parent
INV_DIR=Path(os.environ.get("PHASE7D_INPUT","input/phase6f_d1"))
ARCHIVE=Path(os.environ.get("PHASE7D_ARCHIVE","research-data"))
OUT=Path(os.environ.get("PHASE7D_OUTPUT","reports/phase7d"))
OUT.mkdir(parents=True,exist_ok=True)
PRIMARY=["1HZ30V","BOOM100","CRASH200","JD75","RB100","RDBULL","R_50","stpRNG"]
HORIZONS=[5,15,30,60]
MIN_EVENTS=30

def rolling_max(a,end,n):
    return max(a[max(0,end-n):end]) if end>0 else float("nan")
def rolling_min(a,end,n):
    return min(a[max(0,end-n):end]) if end>0 else float("nan")
def median(a):
    return statistics.median(a) if a else None
def safe_mean(a):
    return statistics.mean(a) if a else None

invfiles=list(INV_DIR.rglob("phase6f_symbol_collection_plan.csv"))
if not invfiles: raise FileNotFoundError("Frozen D.1 inventory not found")
with invfiles[0].open(newline="",encoding="utf-8-sig") as f:
    inv={r["symbol"]:r for r in csv.DictReader(f)}
events=[]; per_symbol=[]; audit=[]
for sym in PRIMARY:
    if sym not in inv: raise ValueError(f"{sym} missing from D.1 inventory")
    r=inv[sym]
    eligible=(float(r["exact_60s_interval_pct"])==100.0 and
      int(r["invalid_prefix_rows"])==0 and int(r["duplicate_prefix_timestamps"])==0 and
      int(r["out_of_order_prefix_rows"])==0 and int(r["gap_intervals_over_60s"])==0 and
      int(r["estimated_missing_minutes_inside_prefix"])==0)
    if not eligible: raise ValueError(f"{sym} does not pass frozen continuity rules")
    path=ARCHIVE/"data"/"2026-12"/f"{sym}.csv"
    if not path.is_file(): raise FileNotFoundError(path)
    digest=hashlib.sha256(path.read_bytes()).hexdigest()
    expected=json.loads(r["source_sha256"])[0]
    if digest!=expected: raise ValueError(f"{sym}: pinned archive hash mismatch")
    limit=int(r["prefix_records_analysed"])
    bars=[]
    with path.open(newline="",encoding="utf-8-sig") as f:
        rd=csv.DictReader(f)
        need={"epoch","open","high","low","close"}
        if not need.issubset(set(rd.fieldnames or [])): raise ValueError(f"{sym}: OHLC schema mismatch")
        for i,row in enumerate(rd):
            if i>=limit: break
            bars.append((int(float(row["epoch"])),float(row["open"]),float(row["high"]),float(row["low"]),float(row["close"])))
    if len(bars)!=limit: raise ValueError(f"{sym}: prefix count mismatch")
    bars.sort(key=lambda x:x[0])
    ts=[x[0] for x in bars]; op=[x[1] for x in bars]; hi=[x[2] for x in bars]; lo=[x[3] for x in bars]; cl=[x[4] for x in bars]
    if any(ts[i]-ts[i-1]!=60 for i in range(1,len(ts))): raise ValueError(f"{sym}: unexpected interval in frozen prefix")
    # Signals are computed using information available at bar i close.
    signal_defs={
      "MOMENTUM_3BAR": lambda i: 1 if cl[i]>cl[i-3] else (-1 if cl[i]<cl[i-3] else 0),
      "ONE_BAR_REVERSAL": lambda i: -1 if cl[i]>op[i] else (1 if cl[i]<op[i] else 0),
      "RANGE_BREAK_20": lambda i: 1 if cl[i]>rolling_max(hi,i,20) else (-1 if cl[i]<rolling_min(lo,i,20) else 0),
      "RANGE_EXPANSION_DIR": lambda i: (1 if cl[i]>op[i] else (-1 if cl[i]<op[i] else 0))
        if (hi[i]-lo[i])>2*median([hi[j]-lo[j] for j in range(max(0,i-20),i)]) else 0
    }
    n=len(bars)
    for name,fn in signal_defs.items():
      for i in range(max(20,3),n-max(HORIZONS)):
        sig=fn(i)
        if not sig: continue
        for h in HORIZONS:
          # Forward close-to-close return from signal close to close h bars later.
          ret=(cl[i+h]/cl[i]-1.0)*100.0*sig if cl[i]>0 else None
          if ret is not None:
            events.append({"symbol":sym,"family":r.get("family",""),"signal":name,"horizon_bars":h,
              "signal_epoch":ts[i],"forward_signed_return_pct":ret})
    audit.append({"symbol":sym,"rows_used":len(bars),"prefix_rows_authorized":limit,
      "first_epoch":ts[0],"last_epoch":ts[-1],"archive_sha256":digest,
      "reserved_holdout_rows_not_read":int(r["reserved_final_20pct_records_not_parsed"])})
# Summaries and per-symbol detail; events remain overlapping by design and are not independent trades.
groups={}
for e in events: groups.setdefault((e["symbol"],e["family"],e["signal"],e["horizon_bars"]),[]).append(e["forward_signed_return_pct"])
for (sym,fam,sig,h),vals in sorted(groups.items()):
    per_symbol.append({"symbol":sym,"family":fam,"signal":sig,"horizon_bars":h,"event_count":len(vals),
      "mean_signed_forward_return_pct":safe_mean(vals),"median_signed_forward_return_pct":median(vals),
      "win_rate_pct":100*sum(v>0 for v in vals)/len(vals),
      "p10_signed_forward_return_pct":sorted(vals)[int(.10*(len(vals)-1))],
      "p90_signed_forward_return_pct":sorted(vals)[int(.90*(len(vals)-1))],
      "screen_status":"INSUFFICIENT_EVENTS" if len(vals)<MIN_EVENTS else "EXPLORATORY_ONLY"})
with (OUT/"phase7d_event_study_by_symbol.csv").open("w",newline="",encoding="utf-8") as f:
    w=csv.DictWriter(f,fieldnames=list(per_symbol[0]));w.writeheader();w.writerows(per_symbol)
with (OUT/"phase7d_input_integrity.csv").open("w",newline="",encoding="utf-8") as f:
    w=csv.DictWriter(f,fieldnames=list(audit[0]));w.writeheader();w.writerows(audit)
# Aggregate only as a descriptive cross-symbol view; not a pooled strategy result.
agg={}
for e in events: agg.setdefault((e["signal"],e["horizon_bars"]),[]).append(e["forward_signed_return_pct"])
aggregate=[]
for (sig,h),vals in sorted(agg.items()):
    aggregate.append({"signal":sig,"horizon_bars":h,"event_count":len(vals),
      "mean_signed_forward_return_pct":safe_mean(vals),"median_signed_forward_return_pct":median(vals),
      "win_rate_pct":100*sum(v>0 for v in vals)/len(vals)})
with (OUT/"phase7d_cross_symbol_descriptive.csv").open("w",newline="",encoding="utf-8") as f:
    w=csv.DictWriter(f,fieldnames=list(aggregate[0]));w.writeheader();w.writerows(aggregate)
report={"project":"D.A.T.E.","phase":"7D — Focused Eight-Instrument Exploratory Event Study",
 "generated_utc":datetime.now(timezone.utc).isoformat(),"symbols":PRIMARY,"symbols_analysed":len(audit),
 "families_represented":len(set(x["symbol"] for x in audit)),
 "total_event_observations":len(events),"signals":["3-bar momentum continuation","one-bar candle-direction reversal",
 "20-bar close breakout","2x prior-20-bar median range expansion in candle direction"],
 "forward_horizons_bars":HORIZONS,"minimum_event_count_for_descriptive_flag":MIN_EVENTS,
 "data_policy":{"archive_commit":"780a3b43f4b05618d14bbd33e510fd55adcc221b",
 "only_frozen_D1_first_80_percent_prefix_read":True,"reserved_final_20_percent_read":False,
 "archive_modified":False,"holdout_modified":False},
 "interpretation_limits":["This is a hypothesis-screening event study, not a backtest or trading strategy.",
 "Signals overlap and observations are not independent; reported event counts overstate independent opportunities.",
 "No spread, commission, slippage, latency, execution, risk sizing, or drawdown is modelled.",
 "Four signal families and four horizons across eight instruments create substantial multiple-testing risk.",
 "The D.1 history is short (about 6.19 days median); results cannot establish consistency or profitability.",
 "Any promising result requires longer history, non-overlapping event analysis, multiple-testing correction, and untouched out-of-sample validation."],
 "safety":{"read_only":True,"trading_operations":"NONE","authentication":False,
 "external_transmission":False,"archive_modified":False,"holdout_modified":False},
 "deployment_status":"NOT_AUTHORIZED"}
(OUT/"phase7d_summary.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
print(json.dumps(report,indent=2))
