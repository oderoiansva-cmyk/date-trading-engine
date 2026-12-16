#!/usr/bin/env python3
"""D.A.T.E. Phase 6F-B — Historical availability probes.
Read-only public market-data requests. No account token, trading, archive writes,
or transmission of archived OHLC data. Only request metadata and response
coverage summaries are written to reports/phase6f_b.
"""
import csv, glob, json, os, time
from datetime import datetime, timezone
from pathlib import Path
import websocket

ARCHIVE_ROOT = Path(os.environ.get("DATE_ARCHIVE_ROOT", "../archive/data"))
OUT = Path("reports/phase6f_b")
WS_URL = "wss://api.derivws.com/trading/v1/options/ws/public"
GRANULARITY = 60
WINDOW_SECONDS = 24 * 60 * 60
COUNT = 1440
TARGET_DAYS = (30, 90, 180)
TIMEOUT = 45
RECENT_PAUSE = 0.55
OLD_PAUSE = 2.6

def iso(epoch):
    return datetime.fromtimestamp(int(epoch), timezone.utc).isoformat()

def archive_start(path):
    earliest = None
    with path.open("r", newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames or "epoch" not in reader.fieldnames:
            raise ValueError(f"{path}: missing epoch column")
        for row in reader:
            try: e = int(float(row["epoch"]))
            except Exception: continue
            if e > 0 and (earliest is None or e < earliest):
                earliest = e
    return earliest

class Client:
    def __init__(self):
        self.ws = None
        self.req_id = 0
    def connect(self):
        self.ws = websocket.create_connection(WS_URL, timeout=TIMEOUT)
    def close(self):
        if self.ws:
            self.ws.close()
            self.ws = None
    def request(self, payload):
        self.req_id += 1
        rid = self.req_id
        req = dict(payload, req_id=rid)
        self.ws.send(json.dumps(req))
        deadline = time.time() + TIMEOUT
        while time.time() < deadline:
            msg = json.loads(self.ws.recv())
            if msg.get("req_id") != rid:
                continue
            if msg.get("error"):
                e = msg["error"]
                raise RuntimeError(f'{e.get("code","API_ERROR")}: {e.get("message","unknown error")}')
            return msg
        raise TimeoutError(f"request {rid} timed out")

def main():
    OUT.mkdir(parents=True, exist_ok=True)
    grouped = {}
    for p in sorted(ARCHIVE_ROOT.rglob("*.csv")):
        grouped.setdefault(p.stem, []).append(p)
    symbols = []
    for sym, paths in sorted(grouped.items()):
        starts = [archive_start(p) for p in paths]
        starts = [x for x in starts if x is not None]
        if starts:
            symbols.append({"symbol": sym, "archive_first_epoch": min(starts),
                            "archive_first_utc": iso(min(starts))})
    results, errors = [], []
    client = Client()
    generated = datetime.now(timezone.utc)
    try:
        client.connect()
        server_time = int(client.request({"time": 1})["time"])
        for item in symbols:
            sym = item["symbol"]
            base = item["archive_first_epoch"]
            for days in TARGET_DAYS:
                # Probe a single 24-hour window ending immediately before
                # the existing archive's earliest candle minus target depth.
                end = base - (days * 86400)
                end = (end // GRANULARITY) * GRANULARITY
                start = end - WINDOW_SECONDS
                old_request = start < server_time - 60 * 86400 or end < server_time - 60 * 86400
                req = {"ticks_history": sym, "style": "candles",
                       "granularity": GRANULARITY, "start": start,
                       "end": end, "count": COUNT}
                record = {**item, "target_days_before_archive": days,
                          "probe_start_epoch": start, "probe_end_epoch": end,
                          "probe_start_utc": iso(start), "probe_end_utc": iso(end),
                          "request_count": COUNT, "historical_rate_bucket": old_request}
                try:
                    response = client.request(req)
                    candles = response.get("candles", [])
                    epochs = []
                    malformed = 0
                    for c in candles:
                        try: epochs.append(int(c["epoch"]))
                        except Exception: malformed += 1
                    epochs.sort()
                    unique = sorted(set(epochs))
                    intervals = [unique[i]-unique[i-1] for i in range(1,len(unique))]
                    record.update({
                        "status": "DATA_RETURNED" if unique else "EMPTY_RESPONSE",
                        "candles_returned": len(candles),
                        "valid_timestamps": len(epochs),
                        "unique_timestamps": len(unique),
                        "malformed_candles": malformed,
                        "first_returned_utc": iso(unique[0]) if unique else None,
                        "last_returned_utc": iso(unique[-1]) if unique else None,
                        "first_returned_epoch": unique[0] if unique else None,
                        "last_returned_epoch": unique[-1] if unique else None,
                        "min_interval_seconds": min(intervals) if intervals else None,
                        "max_interval_seconds": max(intervals) if intervals else None,
                        "full_day_coverage": bool(unique and unique[0] <= start + 60 and unique[-1] >= end - 60),
                        "response_message_type": response.get("msg_type")
                    })
                except Exception as e:
                    record.update({"status":"REQUEST_ERROR","error":str(e)})
                    errors.append({"symbol":sym,"target_days":days,"error":str(e)})
                results.append(record)
                print(f'{sym} {days}d: {record["status"]} rows={record.get("candles_returned",0)}', flush=True)
                time.sleep(OLD_PAUSE if old_request else RECENT_PAUSE)
    finally:
        client.close()
    fields = list(dict.fromkeys(k for r in results for k in r))
    with (OUT/"phase6f_b_availability_probes.csv").open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=fields); w.writeheader(); w.writerows(results)
    summary = {
        "engine":"D.A.T.E. Phase 6F-B Historical Availability Probe",
        "version":"1.00","generated_at_utc":generated.isoformat(),
        "server_time_utc":iso(server_time),
        "symbols_probed":len(symbols),"probe_requests":len(results),
        "targets_days":list(TARGET_DAYS),"window_per_probe_hours":24,
        "counts_by_status":{},
        "counts_by_target":{},
        "errors":errors,
        "safety":{"read_only":True,"public_market_data_only":True,
          "authentication":False,"trading_operations":"NONE",
          "archive_modified":False,"archived_OHLC_transmitted":False,
          "probe_scope":"One 24-hour M1 window at each target depth per symbol",
          "interpretation":"A successful point-in-time window demonstrates data at that window only; it does not prove continuous availability throughout the entire backfill interval."}
    }
    for r in results:
        summary["counts_by_status"][r["status"]] = summary["counts_by_status"].get(r["status"],0)+1
        k=str(r["target_days_before_archive"])
        bucket=summary["counts_by_target"].setdefault(k,{"DATA_RETURNED":0,"EMPTY_RESPONSE":0,"REQUEST_ERROR":0,"full_day_coverage":0})
        bucket[r["status"]]=bucket.get(r["status"],0)+1
        if r.get("full_day_coverage"): bucket["full_day_coverage"]+=1
    (OUT/"phase6f_b_summary.json").write_text(json.dumps(summary,indent=2),encoding="utf-8")
    print(json.dumps(summary,indent=2),flush=True)
    if errors: raise RuntimeError(f'{len(errors)} availability probe requests failed; inspect report')

if __name__=="__main__": main()
