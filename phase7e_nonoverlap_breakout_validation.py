#!/usr/bin/env python3
"""D.A.T.E. Phase 7E — non-overlapping breakout robustness check.

Uses only the frozen D.1 first-80% prefix. This is NOT out-of-sample validation:
the prefix was already used for Phase 7D hypothesis discovery. The final 20%
is never read. Read-only; no trading, authentication, or external transmission.
"""
import csv, hashlib, json, math, os, statistics
from datetime import datetime, timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parent
INV_DIR=Path(os.environ.get("PHASE7E_INPUT","input/phase6f_d1"))
ARCHIVE=Path(os.environ.get("PHASE7E_ARCHIVE","research-data"))
OUT=Path(os.environ.get("PHASE7E_OUTPUT","reports/phase7e"))
OUT.mkdir(parents=True,exist_ok=True)
SYMBOLS=["1HZ30V","BOOM100","CRASH200","JD75","RB100","RDBULL","R_50","stpRNG"]
HORIZONS=[5,15,30,60]
LOOKBACK=20
NONOVERLAP_GAP=60
MIN_EVENTS_FOR_TEST=10

def exact_two_sided_binomial(k,n):
    if n<=0:return None
    probs=[math.comb(n,j)*(0.5**n) for j in range(n+1)]
    pk=probs[k]
    return min(1.0,sum(p for p in probs if p<=pk+1e-15))
def wilson(k,n,z=1.959963984540054):
    if n<=0:return (None,None)
    p=k/n; den=1+z*z/n
    centre=(p+z*z/(2*n))/den
    half=z*math.sqrt(p*(1-p)/n+z*z/(4*n*n))/den
    return (100*(centre-half),100*(centre+half))
def holm(rows):
    eligible=[r for r in rows if r["raw_p_value_two_sided"] is not None]
    ordered=sorted(eligible,key=lambda r:r["raw_p_value_two_sided"])
    m=len(ordered); running=0.0
    for rank,r in enumerate(ordered):
        adj=min(1.0,(m-rank)*r["raw_p_value_two_sided"])
        running=max(running,adj)
        r["holm_adjusted_p_value"]=running
    for r in rows:
        if r["raw_p_value_two_sided"] is None:r["holm_adjusted_p_value"]=None
        r["holm_significant_05"]=bool(r["holm_adjusted_p_value"] is not None and r["holm_adjusted_p_value"]<0.05)

inventory_files=list(INV_DIR.rglob("phase6f_symbol_collection_plan.csv"))
if not inventory_files: raise FileNotFoundError("Frozen D.1 inventory not found")
with inventory_files[0].open(newline="",encoding="utf-8-sig") as f:
    inventory={r["symbol"]:r for r in csv.DictReader(f)}

all_events=[]; audits=[]
for symbol in SYMBOLS:
    if symbol not in inventory: raise ValueError(f"{symbol}: missing from D.1 inventory")
    meta=inventory[symbol]
    checks=(float(meta["exact_60s_interval_pct"])==100.0 and
        int(meta["invalid_prefix_rows"])==0 and int(meta["duplicate_prefix_timestamps"])==0 and
        int(meta["out_of_order_prefix_rows"])==0 and int(meta["gap_intervals_over_60s"])==0 and
        int(meta["estimated_missing_minutes_inside_prefix"])==0)
    if not checks: raise ValueError(f"{symbol}: frozen D.1 continuity qualification failed")
    source=ARCHIVE/"data"/"2026-12"/(symbol+".csv")
    if not source.is_file(): raise FileNotFoundError(source)
    digest=hashlib.sha256(source.read_bytes()).hexdigest()
    expected=json.loads(meta["source_sha256"])[0]
    if digest!=expected: raise ValueError(f"{symbol}: pinned archive SHA-256 mismatch")
    limit=int(meta["prefix_records_analysed"])
    bars=[]
    with source.open(newline="",encoding="utf-8-sig") as f:
        reader=csv.DictReader(f)
        required={"epoch","open","high","low","close"}
        if not required.issubset(set(reader.fieldnames or [])): raise ValueError(f"{symbol}: OHLC schema mismatch")
        for row_no,row in enumerate(reader):
            if row_no>=limit: break
            bar=(int(float(row["epoch"])),float(row["open"]),float(row["high"]),float(row["low"]),float(row["close"]))
            if not all(math.isfinite(x) for x in bar[1:]) or bar[1]<=0 or bar[2]<max(bar[1],bar[4]) or bar[3]>min(bar[1],bar[4]) or bar[3]<=0:
                raise ValueError(f"{symbol}: malformed OHLC at prefix row {row_no}")
            bars.append(bar)
    if len(bars)!=limit: raise ValueError(f"{symbol}: prefix row count mismatch")
    bars.sort(key=lambda b:b[0])
    if any(bars[i][0]-bars[i-1][0]!=60 for i in range(1,len(bars))):
        raise ValueError(f"{symbol}: non-60-second interval in authorized prefix")
    ts=[b[0] for b in bars]; hi=[b[2] for b in bars]; lo=[b[3] for b in bars]; cl=[b[4] for b in bars]
    chosen=[]; last_index=-10**9
    # A close beyond the preceding 20 completed bars' high/low defines a breakout.
    # Signals are sampled chronologically; each selected event's 60-bar outcome
    # window must finish before another event can be selected.
    for i in range(LOOKBACK,len(bars)-max(HORIZONS)):
        prior_high=max(hi[i-LOOKBACK:i]); prior_low=min(lo[i-LOOKBACK:i])
        direction=1 if cl[i]>prior_high else (-1 if cl[i]<prior_low else 0)
        if not direction or i-last_index<=NONOVERLAP_GAP: continue
        entry=cl[i]
        future=bars[i+1:i+NONOVERLAP_GAP+1]
        favourable=[]; adverse=[]
        for b in future:
            favourable.extend([direction*(b[2]/entry-1)*100,direction*(b[3]/entry-1)*100])
            adverse.extend([direction*(b[2]/entry-1)*100,direction*(b[3]/entry-1)*100])
        ev={"symbol":symbol,"family":meta.get("family",""),"signal_epoch":ts[i],
            "direction":"LONG" if direction==1 else "SHORT","entry_close":entry,
            "prior_20_high":prior_high,"prior_20_low":prior_low,
            "mfe_60bar_pct":max(favourable),"mae_60bar_pct":min(adverse)}
        for h in HORIZONS:
            ev[f"signed_close_return_{h}bar_pct"]=direction*(cl[i+h]/entry-1)*100
        chosen.append(ev); last_index=i
    all_events.extend(chosen)
    audits.append({"symbol":symbol,"prefix_rows_read":len(bars),"prefix_rows_authorized":limit,
      "reserved_final_20pct_rows_not_read":int(meta["reserved_final_20pct_records_not_parsed"]),
      "archive_sha256_verified":digest,"first_epoch":ts[0],"last_epoch":ts[-1],
      "nonoverlapping_events_selected":len(chosen),"continuity_verified":True})

# Summaries are per instrument and horizon. A two-sided exact binomial test is
# against a 50% win probability; it is descriptive and not a profitability test.
summaries=[]
for symbol in SYMBOLS:
    subset=[e for e in all_events if e["symbol"]==symbol]
    for h in HORIZONS:
        vals=[e[f"signed_close_return_{h}bar_pct"] for e in subset]
        wins=sum(v>0 for v in vals); n=len(vals)
        low,high=wilson(wins,n)
        p=exact_two_sided_binomial(wins,n) if n>=MIN_EVENTS_FOR_TEST else None
        summaries.append({"symbol":symbol,"horizon_bars":h,"event_count":n,"wins":wins,
          "win_rate_pct":100*wins/n if n else None,"win_rate_wilson_95_low_pct":low,
          "win_rate_wilson_95_high_pct":high,
          "mean_signed_close_return_pct":statistics.mean(vals) if vals else None,
          "median_signed_close_return_pct":statistics.median(vals) if vals else None,
          "mean_mfe_60bar_pct":statistics.mean(e["mfe_60bar_pct"] for e in subset) if subset else None,
          "median_mfe_60bar_pct":statistics.median(e["mfe_60bar_pct"] for e in subset) if subset else None,
          "mean_mae_60bar_pct":statistics.mean(e["mae_60bar_pct"] for e in subset) if subset else None,
          "median_mae_60bar_pct":statistics.median(e["mae_60bar_pct"] for e in subset) if subset else None,
          "raw_p_value_two_sided":p,"holm_adjusted_p_value":None,"holm_significant_05":False,
          "test_status":"TESTED" if p is not None else "INSUFFICIENT_EVENTS"})
holm(summaries)

def write_csv(name,rows):
    if not rows: return
    with (OUT/name).open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0].keys()));w.writeheader();w.writerows(rows)
write_csv("phase7e_nonoverlap_events.csv",all_events)
write_csv("phase7e_by_symbol_horizon.csv",summaries)
write_csv("phase7e_input_integrity.csv",audits)
report={"project":"D.A.T.E.","phase":"7E — Non-overlapping Breakout Robustness Check",
 "generated_utc":datetime.now(timezone.utc).isoformat(),"symbols":SYMBOLS,
 "symbols_analysed":len(audits),"total_nonoverlapping_events":len(all_events),
 "frozen_rule":{"signal":"At completed M1 bar close, close exceeds the prior 20 completed bars' high or falls below their low.",
   "lookback_bars":LOOKBACK,"event_spacing":"Selected events are separated by more than 60 bars; each 60-bar forward outcome window is complete before the next selected event.",
   "horizons_bars":HORIZONS,"primary_test":"Two-sided exact binomial test of win probability against 50%, per symbol and horizon.",
   "multiplicity":"Holm correction across all eligible symbol × horizon tests (maximum 32).",
   "minimum_events_for_inferential_screen":MIN_EVENTS_FOR_TEST},
 "data_policy":{"archive_commit":"780a3b43f4b05618d14bbd33e510fd55adcc221b",
   "only_frozen_D1_first_80_percent_prefix_read":True,"reserved_final_20_percent_read":False,
   "archive_modified":False,"holdout_modified":False},
 "interpretation_limits":["This is a non-overlapping robustness check on the same first-80% prefix used for Phase 7D discovery; it is NOT independent out-of-sample validation.",
   "Non-overlap reduces event dependence but does not remove selection bias or all dependence in market outcomes.",
   "A win means signed close-to-close return is positive; it does not mean a trade would be profitable after spread, commission, slippage, financing, or execution constraints.",
   "MFE/MAE are price-path excursions from signal close and do not model executable fills or stop/target rules.",
   "The archive history is short; statistical tests are screening diagnostics, not proof of a durable edge.",
   "Any candidate must be frozen before the reserved final 20% is opened for a separately approved holdout test, with realistic costs and risk controls."],
 "safety":{"read_only":True,"trading_operations":"NONE","authentication":False,
   "external_transmission":False,"archive_modified":False,"holdout_modified":False},
 "deployment_status":"NOT_AUTHORIZED"}
(OUT/"phase7e_summary.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
print(json.dumps(report,indent=2))
