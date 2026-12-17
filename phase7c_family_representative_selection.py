#!/usr/bin/env python3
"""D.A.T.E. Phase 7C — select representative instruments for focused research.

Selection is based on closeness to each family's median descriptive profile,
not on profit, backtest performance, or a fitted trading rule. All 47 remain
eligible; this only defines a first-pass research order.
"""
import csv,json,os,statistics
from collections import defaultdict
from datetime import datetime,timezone
from pathlib import Path

INPUT=Path(os.environ.get("PHASE7C_INPUT","input/phase7b"))
OUT=Path(os.environ.get("PHASE7C_OUTPUT","reports/phase7c"))
OUT.mkdir(parents=True,exist_ok=True)
files=list(INPUT.rglob("phase7b_instrument_behaviour_profiles.csv"))
if not files: raise FileNotFoundError("Phase 7B profile CSV missing")
with files[0].open(newline="",encoding="utf-8-sig") as f: rows=list(csv.DictReader(f))
if len(rows)!=47: raise SystemExit(f"Expected 47 profiles, found {len(rows)}")
features=["abs_return_p95_pct","return_autocorr_lag1","absolute_return_autocorr_lag1","sign_persistence_pct","range_p95_pct"]
groups=defaultdict(list)
for r in rows:
    for k in features:r[k]=float(r[k]) if r[k] not in ("",None) else None
    groups[r["family"]].append(r)
selected=[]
for family,items in sorted(groups.items()):
    med={k:statistics.median([x[k] for x in items if x[k] is not None]) for k in features}
    scales={}
    for k in features:
        vals=sorted(x[k] for x in items if x[k] is not None)
        if not vals: scales[k]=1.0; continue
        m=med[k]; mad=statistics.median([abs(v-m) for v in vals])
        q1=vals[int((len(vals)-1)*.25)]; q3=vals[int((len(vals)-1)*.75)]
        scales[k]=max(1.4826*mad,(q3-q1)/1.349,abs(m)*1e-6,1e-9)
    ranked=[]
    for x in items:
        d=[((x[k]-med[k])/scales[k])**2 for k in features if x[k] is not None and med[k] is not None]
        distance=(sum(d)/len(d))**0.5 if d else 0.0
        ranked.append((distance,x))
    ranked.sort(key=lambda z:(z[0],z[1]["symbol"]))
    for i,(distance,x) in enumerate(ranked[:2],1):
        selected.append({"family":family,"research_tier":"PRIMARY" if i==1 else "RESERVE",
            "family_representative_order":i,"symbol":x["symbol"],"robust_profile_distance":round(distance,6),
            "selection_basis":"Closest to within-family median across five descriptive metrics; not a profitability ranking.",
            **{k:x[k] for k in features}})
out_fields=["family","research_tier","family_representative_order","symbol","robust_profile_distance","selection_basis"]+features
with (OUT/"phase7c_family_representatives.csv").open("w",newline="",encoding="utf-8") as f:
    w=csv.DictWriter(f,fieldnames=out_fields);w.writeheader();w.writerows(selected)
report={"project":"D.A.T.E.","phase":"7C — Family-Representative Research Selection",
 "generated_utc":datetime.now(timezone.utc).isoformat(),"eligible_universe":47,
 "families":len(groups),"primary_representatives":len(groups),"reserve_representatives":len(groups),
 "first_pass_symbols":[x["symbol"] for x in selected if x["research_tier"]=="PRIMARY"],
 "reserve_symbols":[x["symbol"] for x in selected if x["research_tier"]=="RESERVE"],
 "selection_method":"Within-family robust distance to median profile using p95 absolute return, lag-1 return autocorrelation, lag-1 absolute-return autocorrelation, directional persistence, and p95 range.",
 "important_limit":"This is a workload-prioritisation device only. It does not identify a trading edge or imply that selected instruments are more profitable. All 47 remain in the eligible universe.",
 "safety":{"read_only":True,"trading_operations":"NONE","external_transmission":False,"archive_modified":False,"holdout_modified":False},
 "deployment_status":"NOT_AUTHORIZED"}
(OUT/"phase7c_summary.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
print(json.dumps(report,indent=2))
