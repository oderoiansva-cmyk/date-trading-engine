#!/usr/bin/env python3
"""D.A.T.E. Phase 6F-D.4A — targeted historical gap diagnostics.

Public unauthenticated M1 candle probes around gaps found in D.4.
Read-only; no trading; no archive access or modification.
"""
import json, time
from datetime import datetime, timezone
from pathlib import Path
import websocket

URL = "wss://api.derivws.com/trading/v1/options/ws/public"
SYMBOLS = ["BOOM100", "CRASH100", "JD10", "RB100", "RDBEAR", "R_10", "stpRNG"]
# UTC windows bracket each observed D.4 gap with surrounding candles.
WINDOWS = [
    ("GAP_23M_20261118", "2026-11-18T00:35:00Z", "2026-11-18T01:20:00Z"),
    ("GAP_2M_20261119", "2026-11-19T02:45:00Z", "2026-11-19T03:10:00Z"),
    ("GAP_1M_20261120_0302", "2026-11-20T02:50:00Z", "2026-11-20T03:15:00Z"),
    ("GAP_5M_20261120_0631", "2026-11-20T06:20:00Z", "2026-11-20T06:45:00Z"),
]
OUT = Path("reports/phase6f_d4a")
def epoch(s):
    return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())
def iso(e):
    return datetime.fromtimestamp(int(e), timezone.utc).isoformat()
class Client:
    def __init__(self):
        self.ws = websocket.create_connection(URL, timeout=45)
        self.rid = 0
    def request(self, payload):
        self.rid += 1
        rid = self.rid
        self.ws.send(json.dumps(dict(payload, req_id=rid)))
        deadline = time.time() + 45
        while time.time() < deadline:
            msg = json.loads(self.ws.recv())
            if msg.get("req_id") != rid:
                continue
            if msg.get("error"):
                err = msg["error"]
                raise RuntimeError(f'{err.get("code")}: {err.get("message")}')
            return msg
        raise TimeoutError(f"request {rid} timed out")
    def close(self):
        self.ws.close()
def main():
    OUT.mkdir(parents=True, exist_ok=True)
    c = Client()
    rows = []
    try:
        server_time = int(c.request({"time": 1})["time"])
        for name, a, b in WINDOWS:
            start, end = epoch(a), epoch(b)
            for symbol in SYMBOLS:
                item = {"window": name, "symbol": symbol, "start_utc": iso(start), "end_utc": iso(end)}
                try:
                    msg = c.request({"ticks_history": symbol, "style": "candles",
                                     "granularity": 60, "start": start, "end": end})
                    candles = msg.get("candles", [])
                    observed = sorted({int(x["epoch"]) for x in candles
                                       if int(x["epoch"]) >= start and int(x["epoch"]) <= end
                                       and int(x["epoch"]) + 60 <= server_time})
                    expected = list(range(start, end + 60, 60))
                    missing = sorted(set(expected) - set(observed))
                    item.update({
                        "status": "RESPONSE_RECEIVED",
                        "raw_candles": len(candles),
                        "unique_completed_candles": len(observed),
                        "missing_minutes_in_window": len(missing),
                        "first_missing_utc": iso(missing[0]) if missing else None,
                        "last_missing_utc": iso(missing[-1]) if missing else None,
                        "first_observed_utc": iso(observed[0]) if observed else None,
                        "last_observed_utc": iso(observed[-1]) if observed else None,
                        "observed_epochs_utc": [iso(x) for x in observed],
                    })
                except Exception as ex:
                    item.update({"status": "REQUEST_ERROR", "error": str(ex)})
                rows.append(item)
                time.sleep(0.35)
    finally:
        c.close()
    report = {
        "project": "D.A.T.E.", "phase": "6F-D.4A",
        "title": "Targeted Historical Gap Diagnostics", "version": "1.00",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "server_time_utc": iso(server_time), "symbols": SYMBOLS,
        "windows": [{"name": n, "start_utc": a, "end_utc": b} for n,a,b in WINDOWS],
        "probe_count": len(rows), "results": rows,
        "safety": {"read_only": True, "authentication": False,
                   "trading_operations": "NONE", "archive_read": False,
                   "archive_modified": False, "external_transmission_of_archive_data": False},
        "interpretation": "These probes test whether candles are returned around previously observed gaps. A missing candle in this API response is not automatically proof of a market closure; compare across symbols and retain uncertainty."
    }
    (OUT / "phase6f_d4a_gap_diagnostics.json").write_text(json.dumps(report, indent=2)+"\n")
    print(json.dumps({"probe_count": len(rows),
                      "responses": sum(x["status"]=="RESPONSE_RECEIVED" for x in rows),
                      "errors": sum(x["status"]!="RESPONSE_RECEIVED" for x in rows),
                      "output": str(OUT / "phase6f_d4a_gap_diagnostics.json")}, indent=2))
if __name__ == "__main__":
    main()
