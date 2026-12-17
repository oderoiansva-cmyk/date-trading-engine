#!/usr/bin/env python3
"""D.A.T.E. Phase 7I — final reserve-only frozen discovery sweep.

Reads only the inventory-authorized first 80% prefix of the immutable D.1
archive. No holdout parsing, trading, authentication, or external transmission.
"""
import csv, hashlib, json, math, os, statistics
from datetime import datetime, timezone
from pathlib import Path

ARCHIVE=Path(os.environ.get("PHASE7I_ARCHIVE","research-data"))
INV_DIR=Path(os.environ.get("PHASE7I_INPUT","input/phase6f_d1"))
OUT=Path(os.environ.get("PHASE7I_OUTPUT","reports/phase7i"))
OUT.mkdir(parents=True,exist_ok=True)
SYMBOLS=["1HZ50V","BOOM150N","CRASH150N","JD10","RB200","RDBEAR","R_75","stpRNG3"]
FAMILIES=["MOMENTUM_3BAR","ONE_BAR_REVERSAL","RANGE_BREAK_20","RANGE_EXPANSION_DIR"]
HORIZONS=[5,15,30,60]
MIN_EVENTS=30
FAMILY_SIZE=len(SYMBOLS)*len(FAMILIES)*len(HORIZONS)

def median(xs): return statistics.median(xs)
def choose(n,k): return math.comb(n,k)
def exact_two_sided(k,n):
    if n<=0: return 1.0
    denom=2**n
    probs=[choose(n,j)/denom for j in range(n+1)]
    observed=probs[k]
    return min(1.0,sum(p for p in probs if p<=observed+1e-15))
def wilson(k,n,z=1.959963984540054):
    if n<=0: return (None,None)
    p=k/n; z2=z*z; d=1+z2/n
    c=(p+z2/(2*n))/d
    m=z*math.sqrt((p*(1-p)/n)+z2/(4*n*n))/d
    return c-m,c+m
def holm(rows):
    ordered=sorted(rows,key=lambda r:(r["raw_p"],r["symbol"],r["signal"],r["horizon_bars"]))
    running=0.0; m=len(ordered)
    for i,r in enumerate(ordered):
        adj=min(1.0,(m-i)*r["raw_p"])
        running=max(running,adj)
        r["holm_adjusted_p"]=running

inventory_files=list(INV_DIR.rglob("phase6f_symbol_collection_plan.csv"))
if not inventory_files: raise FileNotFoundError("Frozen D.1 inventory CSV not found")
with inventory_files[0].open(newline="",encoding="utf-8-sig") as f:
    inventory={r["symbol"]:r for r in csv.DictReader(f)}
audit=[]; all_rows=[]
for symbol in SYMBOLS:
    if symbol not in inventory: raise ValueError(f"{symbol}: missing from frozen D.1 inventory")
    meta=inventory[symbol]
    if not (float(meta["exact_60s_interval_pct"])==100.0 and
            int(meta["invalid_prefix_rows"])==0 and
            int(meta["duplicate_prefix_timestamps"])==0 and
            int(meta["out_of_order_prefix_rows"])==0 and
            int(meta["gap_intervals_over_60s"])==0 and
            int(meta["estimated_missing_minutes_inside_prefix"])==0):
        raise ValueError(f"{symbol}: frozen prefix continuity qualification failed")
    path=ARCHIVE/"data"/"2026-12"/(symbol+".csv")
    if not path.is_file(): raise FileNotFoundError(path)
    # Hash complete source as opaque bytes for inventory identity; do not decode or parse suffix records.
    digest=hashlib.sha256(path.read_bytes()).hexdigest()
    expected=json.loads(meta["source_sha256"])[0]
    if digest!=expected: raise ValueError(f"{symbol}: pinned archive SHA-256 mismatch")
    limit=int(meta["prefix_records_analysed"])
    bars=[]
    with path.open(newline="",encoding="utf-8-sig") as f:
        reader=csv.DictReader(f)
        required={"epoch","open","high","low","close"}
        if not required.issubset(set(reader.fieldnames or [])):
            raise ValueError(f"{symbol}: OHLC/epoch schema mismatch")
        for idx,row in enumerate(reader):
            if idx>=limit: break
            values=[float(row[k]) for k in ("epoch","open","high","low","close")]
            if not all(math.isfinite(v) for v in values): raise ValueError(f"{symbol}: non-finite data at prefix row {idx}")
            epoch,op,hi,lo,cl=values
            if epoch!=int(epoch): raise ValueError(f"{symbol}: non-integer epoch at prefix row {idx}")
            if min(op,hi,lo,cl)<=0:
                raise ValueError(f"{symbol}: non-positive price at prefix row {idx}")
            if not (hi>=max(op,cl) and lo<=min(op,cl) and hi>=lo):
                raise ValueError(f"{symbol}: invalid OHLC at prefix row {idx}")
            bars.append((int(epoch),op,hi,lo,cl))
    if len(bars)!=limit: raise ValueError(f"{symbol}: prefix row count mismatch")
    if len(bars)<100: raise ValueError(f"{symbol}: insufficient prefix length")
    for j in range(1,len(bars)):
        if bars[j][0]-bars[j-1][0]!=60:
            raise ValueError(f"{symbol}: timestamp sequence not exact 60 seconds at prefix index {j}")
    epochs=[b[0] for b in bars]; op=[b[1] for b in bars]; hi=[b[2] for b in bars]
    lo=[b[3] for b in bars]; cl=[b[4] for b in bars]; ranges=[hi[i]-lo[i] for i in range(len(bars))]
    audit.append({"symbol":symbol,"prefix_rows_read":len(bars),"authorized_prefix_rows":limit,
      "first_epoch":epochs[0],"last_epoch":epochs[-1],"sha256":digest,
      "reserved_suffix_rows_not_parsed":int(meta["reserved_final_20pct_records_not_parsed"]),
      "continuity":"PASS","ohlc":"PASS","hash":"PASS"})
    # Generate each signal family and greedily enforce >60-bar event spacing.
    for family in FAMILIES:
        candidates=[]
        for i in range(20,len(bars)-60):
            direction=0
            if family=="MOMENTUM_3BAR":
                direction=1 if cl[i]>cl[i-3] else (-1 if cl[i]<cl[i-3] else 0)
            elif family=="ONE_BAR_REVERSAL":
                direction=-1 if cl[i]>op[i] else (1 if cl[i]<op[i] else 0)
            elif family=="RANGE_BREAK_20":
                direction=1 if cl[i]>max(hi[i-20:i]) else (-1 if cl[i]<min(lo[i-20:i]) else 0)
            elif family=="RANGE_EXPANSION_DIR":
                direction=(1 if cl[i]>op[i] else (-1 if cl[i]<op[i] else 0)) if ranges[i]>2.0*median(ranges[i-20:i]) else 0
            if direction: candidates.append((i,direction))
        selected=[]; last=-10**12
        for i,direction in candidates:
            if i-last>60:
                selected.append((i,direction)); last=i
        for i,direction in selected:
            for h in HORIZONS:
                signed=100.0*(cl[i+h]/cl[i]-1.0)*direction
                all_rows.append({"symbol":symbol,"signal":family,"horizon_bars":h,
                    "event_index":i,"signal_epoch":epochs[i],"signed_return_pct":signed})

# Build exactly 128 test slots, including underpowered slots as p=1.
summary=[]; event_csv=[]
for symbol in SYMBOLS:
  for family in FAMILIES:
    for h in HORIZONS:
      vals=[r["signed_return_pct"] for r in all_rows if r["symbol"]==symbol and r["signal"]==family and r["horizon_bars"]==h]
      wins=sum(v>0 for v in vals); losses=sum(v<0 for v in vals); zeros=sum(v==0 for v in vals)
      n_nonzero=wins+losses
      raw=exact_two_sided(wins,n_nonzero) if len(vals)>=MIN_EVENTS and n_nonzero else 1.0
      lower,upper=wilson(wins,n_nonzero) if n_nonzero else (None,None)
      rec={"symbol":symbol,"signal":family,"horizon_bars":h,"event_count":len(vals),
        "wins":wins,"losses":losses,"zeros":zeros,"nonzero_count":n_nonzero,
        "win_rate_pct":100*wins/n_nonzero if n_nonzero else None,
        "wilson_95_lower_pct":100*lower if lower is not None else None,
        "wilson_95_upper_pct":100*upper if upper is not None else None,
        "mean_signed_return_pct":statistics.mean(vals) if vals else None,
        "median_signed_return_pct":median(vals) if vals else None,
        "raw_p":raw,"holm_adjusted_p":None,
        "screen_status":"UNDERPOWERED" if len(vals)<MIN_EVENTS else "TESTED"}
      summary.append(rec)
holm(summary)
# Chronological half diagnostics for any cell that is Holm-significant and meets minimum count.
diagnostics=[]
for rec in summary:
    if rec["event_count"]<MIN_EVENTS or rec["holm_adjusted_p"]>=0.05: continue
    ev=sorted([r for r in all_rows if r["symbol"]==rec["symbol"] and r["signal"]==rec["signal"] and r["horizon_bars"]==rec["horizon_bars"]],key=lambda x:x["event_index"])
    split=len(ev)//2
    for label,part in (("FIRST_HALF",ev[:split]),("SECOND_HALF",ev[split:])):
        w=sum(x["signed_return_pct"]>0 for x in part); l=sum(x["signed_return_pct"]<0 for x in part); z=len(part)-w-l
        diagnostics.append({"symbol":rec["symbol"],"signal":rec["signal"],"horizon_bars":rec["horizon_bars"],
          "segment":label,"events":len(part),"wins":w,"losses":l,"zeros":z,
          "nonzero_win_rate_pct":100*w/(w+l) if w+l else None,
          "mean_signed_return_pct":statistics.mean(x["signed_return_pct"] for x in part) if part else None,
          "median_signed_return_pct":median([x["signed_return_pct"] for x in part]) if part else None})
    rec["half_diagnostics_required"]=True
    d=[x for x in diagnostics if x["symbol"]==rec["symbol"] and x["signal"]==rec["signal"] and x["horizon_bars"]==rec["horizon_bars"]]
    # Both chronological halves must have positive median and win proportion > 50%.
    rec["half_stability_pass"]=all(x["median_signed_return_pct"] is not None and x["median_signed_return_pct"]>0 and
        x["nonzero_win_rate_pct"] is not None and x["nonzero_win_rate_pct"]>50 for x in d)
eligible=[r for r in summary if r["event_count"]>=MIN_EVENTS and r["holm_adjusted_p"]<0.05 and
    r["wilson_95_lower_pct"] is not None and r["wilson_95_lower_pct"]>50 and
    r["median_signed_return_pct"] is not None and r["median_signed_return_pct"]>0 and
    r.get("half_stability_pass",False)]
eligible.sort(key=lambda r:(r["holm_adjusted_p"],-r["wilson_95_lower_pct"],-r["median_signed_return_pct"]))
candidate=eligible[0] if eligible else None
decision="CANDIDATE_NOMINATED_FOR_SEPARATE_PREREGISTRATION" if candidate else "STOP_NO_CANDIDATE_PASSED_FINAL_DISCOVERY_GATES"
def write_csv(name,rows):
    if not rows: return
    # Some summary records gain optional diagnostic fields only when tested.
    # Use the ordered union so sparse optional fields never abort report writing.
    fieldnames=list(dict.fromkeys(key for row in rows for key in row))
    with (OUT/name).open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=fieldnames,extrasaction="raise")
        w.writeheader()
        w.writerows(rows)
write_csv("phase7i_128_test_summary.csv",summary)
write_csv("phase7i_input_integrity.csv",audit)
write_csv("phase7i_selected_events.csv",all_rows)
write_csv("phase7i_chronological_diagnostics.csv",diagnostics)
report={"project":"D.A.T.E.","phase":"7I — Final Reserve-Only Discovery Sweep","generated_utc":datetime.now(timezone.utc).isoformat(),
 "archive_commit":"780a3b43f4b05618d14bbd33e510fd55adcc221b","symbols":SYMBOLS,"families":FAMILIES,
 "horizons":HORIZONS,"planned_test_count":FAMILY_SIZE,"tests_reported":len(summary),
 "minimum_events":MIN_EVENTS,"event_spacing":"greedy; selected indices separated by more than 60 M1 bars",
 "integrity_all_symbols_pass":len(audit)==len(SYMBOLS),
 "reserved_final_20_percent_parsed":False,"archive_modified":False,
 "decision":decision,"candidate":candidate,
 "stop_rule":"If no candidate is nominated, stop strategy mining on current D.1 archive; no symbol rotation, parameter tuning, or further discovery rounds.",
 "interpretation_limits":["Exploratory discovery only; no independent validation or profitability claim.",
 "Overlapping forward outcomes across distinct signal families/horizons may be correlated; Holm correction covers the 128 planned tests, not every conceivable future analysis.",
 "No spread, commission, slippage, execution, latency, risk sizing, or drawdown is modelled.",
 "The final 20% suffix was not parsed or inspected."],
 "safety":{"read_only":True,"trading_operations":"NONE","authentication":False,"external_transmission":False,
 "deployment_status":"NOT_AUTHORIZED"}}
(OUT/"phase7i_summary.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
print(json.dumps(report,indent=2))
