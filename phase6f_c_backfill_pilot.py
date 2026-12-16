#!/usr/bin/env python3
"""D.A.T.E. Phase 6F-C — isolated 7-day historical backfill pilot.
READ-ONLY with respect to research-data. Requests public historical candles only.
Writes candidate OHLC to reports/phase6f_c/staging/ (workflow artifact only).
No authentication, trading, broker account access, or external transmission.
"""
import csv, json, math, os, time
from datetime import datetime, timezone
from pathlib import Path
import websocket

ARCHIVE_ROOT = Path(os.environ.get("DATE_ARCHIVE_ROOT", "../archive/data"))
OUT = Path("reports/phase6f_c")
STAGING = OUT / "staging"
WS_URL = "wss://api.derivws.com/trading/v1/options/ws/public"
GRANULARITY = 60
DAYS = 7
CHUNK_SECONDS = 86400
TIMEOUT = 45
PAUSE = 0.65
PILOT_SYMBOLS = ["1HZ100V", "R_100", "WLDAUD"]

def iso(e):
    return datetime.fromtimestamp(int(e), timezone.utc).isoformat()

def first_epoch(symbol):
    paths = sorted(ARCHIVE_ROOT.rglob(f"{symbol}.csv"))
    values = []
    for p in paths:
        with p.open("r", newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            if not reader.fieldnames or "epoch" not in reader.fieldnames:
                raise ValueError(f"{p}: missing epoch")
            for row in reader:
                try:
                    x = int(float(row["epoch"]))
                    if x > 0: values.append(x)
                except Exception:
                    continue
    if not values:
        raise ValueError(f"No baseline candles found for {symbol}")
    return min(values)

class Client:
    def __init__(self):
        self.ws=None
        self.req_id=0
    def connect(self):
        self.ws=websocket.create_connection(WS_URL,timeout=TIMEOUT)
    def close(self):
        if self.ws: self.ws.close(); self.ws=None
    def request(self,payload):
        self.req_id+=1
        rid=self.req_id
        self.ws.send(json.dumps(dict(payload,req_id=rid)))
        deadline=time.time()+TIMEOUT
        while time.time()<deadline:
            msg=json.loads(self.ws.recv())
            if msg.get("req_id")!=rid: continue
            if msg.get("error"):
                e=msg["error"]
                raise RuntimeError(f'{e.get("code","API_ERROR")}: {e.get("message","unknown")}')
            return msg
        raise TimeoutError(f"request {rid} timed out")

def main():
    OUT.mkdir(parents=True,exist_ok=True)
    STAGING.mkdir(parents=True,exist_ok=True)
    client=Client()
    report={"engine":"D.A.T.E. Phase 6F-C isolated historical backfill pilot",
      "version":"1.00","generated_at_utc":datetime.now(timezone.utc).isoformat(),
      "pilot_symbols":PILOT_SYMBOLS,"days_per_symbol":DAYS,
      "safety":{"research_data_modified":False,"writes_to":"reports/phase6f_c/staging only",
        "authentication":False,"trading_operations":"NONE","external_transmission":False,
        "candidate_data_is_not_approved_archive":True}}
    summaries=[]
    try:
        client.connect()
        server_time=int(client.request({"time":1})["time"])
        report["server_time_utc"]=iso(server_time)
        for symbol in PILOT_SYMBOLS:
            baseline=first_epoch(symbol)
            end=(baseline//GRANULARITY)*GRANULARITY
            start=end-DAYS*86400
            end=end-GRANULARITY
            all_rows=[]
            errors=[]
            chunks=[]
            cursor=start
            while cursor<end:
                chunk_end=min(cursor+CHUNK_SECONDS-GRANULARITY,end)
                req={"ticks_history":symbol,"style":"candles",
                     "granularity":GRANULARITY,"start":cursor,
                     "end":chunk_end,"count":1440}
                try:
                    response=client.request(req)
                    raw=response.get("candles",[])
                    chunk_rows=[]
                    for c in raw:
                        epoch=int(c["epoch"])
                        vals={k:float(c[k]) for k in ("open","high","low","close")}
                        if epoch<=0 or not all(math.isfinite(v) and v>0 for v in vals.values()):
                            raise ValueError(f"invalid OHLC at {epoch}")
                        if vals["high"]<max(vals["open"],vals["close"],vals["low"]) or vals["low"]>min(vals["open"],vals["close"],vals["high"]):
                            raise ValueError(f"invalid OHLC relationship at {epoch}")
                        if epoch<cursor or epoch>chunk_end or epoch>=baseline:
                            raise ValueError(f"candle outside requested pre-baseline window at {epoch}")
                        if epoch+GRANULARITY>server_time:
                            continue
                        chunk_rows.append({"symbol":symbol,"epoch":epoch,**vals})
                    chunk_rows.sort(key=lambda x:x["epoch"])
                    chunks.append({"start_utc":iso(cursor),"end_utc":iso(chunk_end),
                      "raw_count":len(raw),"valid_count":len(chunk_rows),
                      "first_epoch":chunk_rows[0]["epoch"] if chunk_rows else None,
                      "last_epoch":chunk_rows[-1]["epoch"] if chunk_rows else None})
                    all_rows.extend(chunk_rows)
                except Exception as e:
                    errors.append({"start_utc":iso(cursor),"end_utc":iso(chunk_end),"error":str(e)})
                cursor=chunk_end+GRANULARITY
                time.sleep(PAUSE)
            counts={}
            for row in all_rows: counts[row["epoch"]]=counts.get(row["epoch"],0)+1
            duplicate_count=sum(v-1 for v in counts.values() if v>1)
            unique=sorted({r["epoch"]:r for r in all_rows}.values(),key=lambda x:x["epoch"])
            intervals=[unique[i]["epoch"]-unique[i-1]["epoch"] for i in range(1,len(unique))]
            gaps=[d for d in intervals if d!=GRANULARITY]
            expected=DAYS*1440
            status="PASS" if not errors and not duplicate_count and len(unique)==expected and not gaps else "REVIEW_REQUIRED"
            path=STAGING/f"{symbol}_M1_candidate.csv"
            with path.open("w",newline="",encoding="utf-8") as f:
                w=csv.DictWriter(f,fieldnames=["symbol","epoch","open","high","low","close"])
                w.writeheader(); w.writerows(unique)
            summaries.append({"symbol":symbol,"status":status,
              "baseline_first_epoch":baseline,"baseline_first_utc":iso(baseline),
              "candidate_start_utc":iso(start),"candidate_end_utc":iso(end),
              "expected_minutes":expected,"returned_raw_rows":sum(c["raw_count"] for c in chunks),
              "valid_rows_before_deduplication":len(all_rows),"unique_candidate_rows":len(unique),
              "duplicate_rows":duplicate_count,"non_60s_intervals":len(gaps),
              "first_candidate_utc":iso(unique[0]["epoch"]) if unique else None,
              "last_candidate_utc":iso(unique[-1]["epoch"]) if unique else None,
              "request_errors":errors,"chunks":chunks,
              "candidate_file":str(path)})
            print(f'{symbol}: {status}; unique={len(unique)}/{expected}; duplicates={duplicate_count}; irregular_intervals={len(gaps)}',flush=True)
    finally:
        client.close()
    report["symbols"]=summaries
    report["summary"]={"symbols_tested":len(summaries),
      "symbols_passed":sum(x["status"]=="PASS" for x in summaries),
      "symbols_requiring_review":sum(x["status"]!="PASS" for x in summaries),
      "candidate_rows":sum(x["unique_candidate_rows"] for x in summaries)}
    (OUT/"phase6f_c_pilot_report.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(json.dumps(report["summary"],indent=2),flush=True)
    if report["summary"]["symbols_requiring_review"]:
    if report["summary"]["symbols_requiring_review"]:
        print("REVIEW_REQUIRED: candidates are diagnostic only; do not merge into baseline archive.", flush=True)

if __name__=="__main__": main()
