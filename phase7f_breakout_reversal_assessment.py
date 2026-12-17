#!/usr/bin/env python3
"""D.A.T.E. Phase 7F — reversal-direction assessment of frozen breakouts.

Reassesses the exact Phase 7E event definition on the same authorized D.1
first-80% prefix. This is exploratory follow-up, NOT independent validation.
The reserved final 20% is never read. Read-only; no trading/authentication.
"""
import csv,hashlib,json,math,os,statistics
from datetime import datetime,timezone
from pathlib import Path

INV_DIR=Path(os.environ.get("PHASE7F_INPUT","input/phase6f_d1"))
ARCHIVE=Path(os.environ.get("PHASE7F_ARCHIVE","research-data"))
OUT=Path(os.environ.get("PHASE7F_OUTPUT","reports/phase7f"))
OUT.mkdir(parents=True,exist_ok=True)
SYMBOLS=["1HZ30V","BOOM100","CRASH200","JD75","RB100","RDBULL","R_50","stpRNG"]
HORIZONS=[5,15,30,60]
LOOKBACK=20
GAP=60
MIN_N=10

def exact_p(k,n):
    if n<1:return None
    probs=[math.comb(n,j)*0.5**n for j in range(n+1)]
    pk=probs[k]
    return min(1.0,sum(x for x in probs if x<=pk+1e-15))
def wilson(k,n):
    if n<1:return (None,None)
    z=1.959963984540054;p=k/n;d=1+z*z/n
    c=(p+z*z/(2*n))/d
    q=z*math.sqrt(p*(1-p)/n+z*z/(4*n*n))/d
    return 100*(c-q),100*(c+q)
def adjust_holm(rows):
    valid=[r for r in rows if r["raw_p_value"] is not None]
    valid.sort(key=lambda r:r["raw_p_value"])
    m=len(valid);running=0.0
    for rank,r in enumerate(valid):
        running=max(running,min(1.0,(m-rank)*r["raw_p_value"]))
        r["holm_adjusted_p_value"]=running
    for r in rows:
        r["holm_adjusted_p_value"]=r.get("holm_adjusted_p_value")
        r["holm_significant_05"]=r["holm_adjusted_p_value"] is not None and r["holm_adjusted_p_value"]<.05

files=list(INV_DIR.rglob("phase6f_symbol_collection_plan.csv"))
if not files:raise FileNotFoundError("Frozen D.1 inventory missing")
with files[0].open(newline="",encoding="utf-8-sig") as f: inventory={x["symbol"]:x for x in csv.DictReader(f)}
events=[];audit=[]
for sym in SYMBOLS:
    m=inventory[sym]
    if not (float(m["exact_60s_interval_pct"])==100 and int(m["invalid_prefix_rows"])==0 and int(m["duplicate_prefix_timestamps"])==0 and int(m["out_of_order_prefix_rows"])==0 and int(m["gap_intervals_over_60s"])==0 and int(m["estimated_missing_minutes_inside_prefix"])==0):
        raise ValueError(sym+": D.1 continuity qualification failed")
    src=ARCHIVE/"data"/"2026-12"/(sym+".csv")
    digest=hashlib.sha256(src.read_bytes()).hexdigest()
    if digest!=json.loads(m["source_sha256"])[0]:raise ValueError(sym+": pinned SHA-256 mismatch")
    limit=int(m["prefix_records_analysed"]);bars=[]
    with src.open(newline="",encoding="utf-8-sig") as f:
        rd=csv.DictReader(f)
        for j,r in enumerate(rd):
            if j>=limit:break
            b=(int(float(r["epoch"])),float(r["open"]),float(r["high"]),float(r["low"]),float(r["close"]))
            if not all(math.isfinite(v) for v in b[1:]) or b[1]<=0 or b[2]<max(b[1],b[4]) or b[3]>min(b[1],b[4]) or b[3]<=0:raise ValueError(sym+": malformed OHLC")
            bars.append(b)
    if len(bars)!=limit:raise ValueError(sym+": prefix row count mismatch")
    bars.sort(key=lambda b:b[0])
    if any(bars[i][0]-bars[i-1][0]!=60 for i in range(1,len(bars))):raise ValueError(sym+": interval validation failed")
    ts=[b[0] for b in bars];hi=[b[2] for b in bars];lo=[b[3] for b in bars];cl=[b[4] for b in bars]
    selected=[];last=-10**9
    for i in range(LOOKBACK,len(bars)-max(HORIZONS)):
        ph=max(hi[i-LOOKBACK:i]);pl=min(lo[i-LOOKBACK:i])
        d=1 if cl[i]>ph else (-1 if cl[i]<pl else 0)
        if not d or i-last<=GAP:continue
        e={"symbol":sym,"family":m.get("family",""),"signal_epoch":ts[i],
           "breakout_direction":"LONG" if d==1 else "SHORT","entry_close":cl[i]}
        for h in HORIZONS:
            breakout=d*(cl[i+h]/cl[i]-1)*100
            e[f"breakout_signed_return_{h}bar_pct"]=breakout
            e[f"reversal_signed_return_{h}bar_pct"]=-breakout
        future=bars[i+1:i+GAP+1]
        b_exc=[d*(x/ cl[i]-1)*100 for b in future for x in (b[2],b[3])]
        e["reversal_mfe_60bar_pct"]=-min(b_exc)
        e["reversal_mae_60bar_pct"]=-max(b_exc)
        selected.append(e);last=i
    events.extend(selected)
    audit.append({"symbol":sym,"prefix_rows_read":len(bars),"prefix_rows_authorized":limit,
      "reserved_final_20pct_rows_not_read":int(m["reserved_final_20pct_records_not_parsed"]),
      "archive_sha256_verified":digest,"event_count":len(selected),"continuity_verified":True})

# Primary family: 32 symbol × horizon reversal-win tests; Holm correction across all.
summary=[]
for sym in SYMBOLS:
    group=[e for e in events if e["symbol"]==sym]
    for h in HORIZONS:
        vals=[e[f"reversal_signed_return_{h}bar_pct"] for e in group]
        n=len(vals);wins=sum(v>0 for v in vals);lo,hi=wilson(wins,n)
        p=exact_p(wins,n) if n>=MIN_N else None
        summary.append({"symbol":sym,"horizon_bars":h,"event_count":n,"reversal_wins":wins,
          "reversal_win_rate_pct":100*wins/n if n else None,"wilson_95_low_pct":lo,"wilson_95_high_pct":hi,
          "mean_reversal_return_pct":statistics.mean(vals) if vals else None,
          "median_reversal_return_pct":statistics.median(vals) if vals else None,
          "mean_reversal_mfe_60bar_pct":statistics.mean(e["reversal_mfe_60bar_pct"] for e in group) if group else None,
          "median_reversal_mfe_60bar_pct":statistics.median(e["reversal_mfe_60bar_pct"] for e in group) if group else None,
          "mean_reversal_mae_60bar_pct":statistics.mean(e["reversal_mae_60bar_pct"] for e in group) if group else None,
          "median_reversal_mae_60bar_pct":statistics.median(e["reversal_mae_60bar_pct"] for e in group) if group else None,
          "raw_p_value":p,"holm_adjusted_p_value":None,"holm_significant_05":False,
          "test_status":"TESTED" if p is not None else "INSUFFICIENT_EVENTS"})
adjust_holm(summary)

# RB100-specific diagnostic: split its event sequence into equal chronological halves.
rb=[e for e in events if e["symbol"]=="RB100"]
rb.sort(key=lambda e:e["signal_epoch"])
mid=len(rb)//2
split=[]
for label,part in [("EARLIER_HALF",rb[:mid]),("LATER_HALF",rb[mid:])]:
    for side in ["ALL","LONG_BREAKOUT","SHORT_BREAKOUT"]:
        q=part if side=="ALL" else [e for e in part if e["breakout_direction"]==side.replace("_BREAKOUT","")]
        vals=[e["reversal_signed_return_5bar_pct"] for e in q]
        n=len(vals);w=sum(v>0 for v in vals)
        split.append({"symbol":"RB100","chronological_segment":label,"breakout_side":side,
          "event_count":n,"five_bar_reversal_wins":w,"five_bar_reversal_win_rate_pct":100*w/n if n else None,
          "mean_reversal_return_pct":statistics.mean(vals) if vals else None,
          "median_reversal_return_pct":statistics.median(vals) if vals else None})

def write(name,rows):
    if rows:
        with (OUT/name).open("w",newline="",encoding="utf-8") as f:
            w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
write("phase7f_reversal_event_detail.csv",events)
write("phase7f_reversal_by_symbol_horizon.csv",summary)
write("phase7f_rb100_chronological_diagnostics.csv",split)
write("phase7f_input_integrity.csv",audit)
report={"project":"D.A.T.E.","phase":"7F — Breakout Reversal Hypothesis Assessment",
 "generated_utc":datetime.now(timezone.utc).isoformat(),"symbols_analysed":len(audit),
 "nonoverlapping_events":len(events),"primary_test_family":"32 symbol × horizon reversal win-rate tests",
 "frozen_definition":{"base_signal":"Same 20-bar close breakout and >60-bar event spacing as Phase 7E.",
   "reversal_direction":"Opposite the original breakout direction, entered conceptually at the signal close.",
   "horizons_bars":HORIZONS,"test":"Two-sided exact binomial test against 50%; Holm correction across all 32 tests.",
   "RB100_diagnostic":"Five-bar reversal results split into earlier/later halves of the selected event sequence and breakout direction; descriptive only."},
 "data_policy":{"archive_commit":"780a3b43f4b05618d14bbd33e510fd55adcc221b",
   "only_frozen_D1_first_80_percent_prefix_read":True,"reserved_final_20_percent_read":False,
   "archive_modified":False,"holdout_modified":False},
 "interpretation_limits":["Phase 7F reuses the same prefix that informed Phase 7D/7E; it is not independent confirmation.",
   "The RB100 reversal hypothesis was prompted by the Phase 7E result, so all follow-up findings are selection-biased and exploratory.",
   "Positive close-to-close return does not establish net profitability; spread, commission, slippage, execution, and risk are not modelled.",
   "MFE/MAE are signal-close price excursions, not executable trade outcomes.",
   "Chronological half-splits are stability diagnostics, not a substitute for an untouched holdout.",
   "No strategy or deployment approval is granted."],
 "safety":{"read_only":True,"trading_operations":"NONE","authentication":False,
   "external_transmission":False,"archive_modified":False,"holdout_modified":False},
 "deployment_status":"NOT_AUTHORIZED"}
(OUT/"phase7f_summary.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
print(json.dumps(report,indent=2))
