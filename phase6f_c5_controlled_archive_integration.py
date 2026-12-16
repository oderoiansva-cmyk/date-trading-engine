#!/usr/bin/env python3
"""D.A.T.E. Phase 6F-C.5 controlled archive integration.
Consumes the immutable C.4 Actions artifact; merges only three validated Dec-2026
candidate CSVs. Refuses to write on any mismatch.
"""
import csv, json, math, hashlib
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT=Path(".")
ART=Path("c4-artifact")
SYMBOLS={"1HZ100V":10080,"R_100":10080,"WLDAUD":7016}
MONTH="2026-12"
ARCHIVE_HEADER=["epoch","open","high","low","close"]
CANDIDATE_HEADER=["symbol","epoch","open","high","low","close"]
OUT=ROOT/"reports/phase6f_c5"
STEP=60

def sha(path):
    h=hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""): h.update(chunk)
    return h.hexdigest()

def read_json(path):
    if not path.exists(): raise RuntimeError(f"Missing required evidence: {path}")
    return json.loads(path.read_text(encoding="utf-8"))

def valid_ohlc(row):
    v={k:float(row[k]) for k in ("open","high","low","close")}
    if not all(math.isfinite(x) and x>0 for x in v.values()): raise ValueError("non-positive/non-finite OHLC")
    if v["high"] < max(v["open"],v["close"]) or v["low"] > min(v["open"],v["close"]) or v["high"] < v["low"]: raise ValueError("invalid OHLC range")
    return v

def main():
    c3=read_json(ART/"phase6f_c3/phase6f_c3_validation_report.json")
    c4=read_json(ART/"phase6f_c4/phase6f_c4_archive_integration_readiness.json")
    s3=c3.get("summary",{})
    s4=c4.get("summary",{})
    if c3.get("phase")!="6F-C.3" or s3.get("symbols_passed")!=3 or s3.get("symbols_requiring_review")!=0:
        raise RuntimeError("C.3 is not a clean 3/3 pass")
    if c3.get("safety",{}).get("archive_merge_approved") is not False:
        raise RuntimeError("C.3 safety state unexpected")
    if c4.get("phase")!="6F-C.4" or s4.get("merge_readiness")!="READY_FOR_SEPARATE_APPROVAL":
        raise RuntimeError("C.4 readiness is not approved for this operation")
    if s4.get("symbols_passed")!=3 or s4.get("symbols_requiring_review")!=0 or s4.get("candidate_rows_audited")!=27176:
        raise RuntimeError("C.4 summary mismatch")
    if s4.get("timestamp_collisions")!=0 or s4.get("archive_duplicate_timestamps")!=0:
        raise RuntimeError("C.4 reports collisions or duplicates")
    if c4.get("archive",{}).get("git_revision_before")!="ceaa0f34d2d0be0dcec258770b4e3ebe0fc31c39":
        raise RuntimeError("C.4 audited a different archive revision")
    c4_symbols={x.get("symbol"):x for x in c4.get("symbols",[])}
    if set(c4_symbols)!=set(SYMBOLS): raise RuntimeError("C.4 symbol set mismatch")
    OUT.mkdir(parents=True,exist_ok=True)
    summary={"phase":"6F-C.5","merge_executed":False,"symbols":{},"safety":{"trading_operations":"NONE","authentication":False,"external_transmission":False}}
    for symbol,expected in SYMBOLS.items():
        report=c4_symbols[symbol]
        if report.get("status")!="PASS" or report.get("candidate_rows")!=expected or report.get("timestamp_collisions")!=0:
            raise RuntimeError(f"C.4 symbol gate failed: {symbol}")
        candidate=ART/"phase6f_c"/"staging"/f"{symbol}_M1_candidate.csv"
        target=ROOT/"data"/MONTH/f"{symbol}.csv"
        if not candidate.exists() or not target.exists(): raise RuntimeError(f"Missing candidate/archive file for {symbol}")
        before_hash=sha(target)
        with candidate.open(newline="",encoding="utf-8-sig") as f:
            reader=csv.DictReader(f)
            if reader.fieldnames!=CANDIDATE_HEADER: raise RuntimeError(f"Candidate header mismatch: {symbol}")
            incoming=[]
            for line,row in enumerate(reader,2):
                if row["symbol"]!=symbol: raise RuntimeError(f"Candidate symbol mismatch {symbol}:{line}")
                epoch=int(row["epoch"])
                if epoch<=0 or epoch%STEP: raise RuntimeError(f"Invalid epoch {symbol}:{line}")
                if datetime.fromtimestamp(epoch,timezone.utc).strftime("%Y-%m")!=MONTH: raise RuntimeError(f"Wrong UTC month {symbol}:{line}")
                incoming.append({"epoch":epoch,**valid_ohlc(row)})
        if len(incoming)!=expected or len({x["epoch"] for x in incoming})!=expected:
            raise RuntimeError(f"Candidate count/uniqueness mismatch: {symbol}")
        with target.open(newline="",encoding="utf-8-sig") as f:
            reader=csv.DictReader(f)
            if reader.fieldnames!=ARCHIVE_HEADER: raise RuntimeError(f"Archive header mismatch: {symbol}")
            existing=[]
            for line,row in enumerate(reader,2):
                epoch=int(row["epoch"])
                if epoch<=0 or epoch%STEP: raise RuntimeError(f"Bad archive epoch {symbol}:{line}")
                if datetime.fromtimestamp(epoch,timezone.utc).strftime("%Y-%m")!=MONTH: raise RuntimeError(f"Archive month mismatch {symbol}:{line}")
                existing.append({"epoch":epoch,**valid_ohlc(row)})
        old_epochs=[x["epoch"] for x in existing]
        new_epochs=[x["epoch"] for x in incoming]
        if len(old_epochs)!=len(set(old_epochs)): raise RuntimeError(f"Existing archive duplicates: {symbol}")
        if set(old_epochs)&set(new_epochs): raise RuntimeError(f"Collision during final merge: {symbol}")
        if max(new_epochs)+STEP!=min(old_epochs): raise RuntimeError(f"Boundary is not exactly 60 seconds: {symbol}")
        combined=sorted(existing+incoming,key=lambda x:x["epoch"])
        epochs=[x["epoch"] for x in combined]
        if any(b<=a for a,b in zip(epochs,epochs[1:])): raise RuntimeError(f"Post-merge ordering failure: {symbol}")
        temp=target.with_suffix(".csv.tmp")
        with temp.open("w",newline="",encoding="utf-8") as f:
            writer=csv.DictWriter(f,fieldnames=ARCHIVE_HEADER,lineterminator="\n")
            writer.writeheader()
            for row in combined:
                writer.writerow({k:(row[k] if k=="epoch" else format(row[k],".15g")) for k in ARCHIVE_HEADER})
        temp.replace(target)
        after_hash=sha(target)
        with target.open(newline="",encoding="utf-8") as f:
            check=list(csv.DictReader(f))
        if len(check)!=len(existing)+expected or [int(x["epoch"]) for x in check]!=epochs:
            raise RuntimeError(f"Post-write verification failed: {symbol}")
        summary["symbols"][symbol]={"candidate_rows_added":expected,"archive_rows_before":len(existing),"archive_rows_after":len(check),"sha256_before":before_hash,"sha256_after":after_hash,"first_added_epoch":min(new_epochs),"last_added_epoch":max(new_epochs),"status":"PASS"}
    summary["summary"]={"symbols_integrated":3,"candidate_rows_added":27176,"post_merge_checks":"PASS"}
    summary["merge_executed"]=True
    (OUT/"phase6f_c5_integration_report.json").write_text(json.dumps(summary,indent=2,sort_keys=True)+"\n",encoding="utf-8")
    with (OUT/"phase6f_c5_integration_manifest.csv").open("w",newline="",encoding="utf-8") as f:
        w=csv.writer(f,lineterminator="\\n"); w.writerow(["symbol","candidate_rows_added","archive_rows_before","archive_rows_after","status"])
        for s,x in summary["symbols"].items(): w.writerow([s,x["candidate_rows_added"],x["archive_rows_before"],x["archive_rows_after"],x["status"]])
    print(json.dumps(summary,indent=2))
if __name__=="__main__": main()
