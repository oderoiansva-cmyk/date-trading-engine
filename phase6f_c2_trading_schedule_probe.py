#!/usr/bin/env python3
"""D.A.T.E. Phase 6F-C.2 — verify WLDAUD trading schedule around an observed M1 gap.
READ-ONLY public schedule queries only. No account authentication, trading, archive writes,
or external transmission. Evidence is written to a workflow artifact under reports/phase6f_c2/.
"""
import json
import time
from datetime import datetime, timezone
from pathlib import Path
import websocket

WS_URL = "wss://api.derivws.com/trading/v1/options/ws/public"
SYMBOL = "WLDAUD"
DATES = ["2026-12-04", "2026-12-05", "2026-12-06", "2026-12-07"]
TIMEOUT = 45
OUT = Path("reports/phase6f_c2")

# Gap observed in the Phase 6F-C.1 artifact. Epochs are UTC.
OBSERVED_GAP = {
    "last_observed_epoch": 1796417700,
    "last_observed_utc": "2026-12-04T20:55:00+00:00",
    "next_observed_epoch": 1796601600,
    "next_observed_utc": "2026-12-07T00:00:00+00:00",
    "missing_minutes": 3064,
    "first_missing_utc": "2026-12-04T20:56:00+00:00",
    "last_missing_utc": "2026-12-06T23:59:00+00:00",
}

def iso_now():
    return datetime.now(timezone.utc).isoformat()

def find_symbol_entries(node, path=()):
    found = []
    if isinstance(node, dict):
        if node.get("symbol") == SYMBOL or node.get("underlying_symbol") == SYMBOL:
            found.append({"hierarchy": list(path), "entry": node})
        for key, value in node.items():
            next_path = path + (f"{key}={value}" if key in ("name", "market", "submarket") and isinstance(value, (str, int)) else str(key),)
            found.extend(find_symbol_entries(value, next_path))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            found.extend(find_symbol_entries(value, path + (f"[{index}]",)))
    return found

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
        self.ws.send(json.dumps(dict(payload, req_id=rid)))
        deadline = time.time() + TIMEOUT
        while time.time() < deadline:
            message = json.loads(self.ws.recv())
            if message.get("req_id") != rid:
                continue
            if message.get("error"):
                error = message["error"]
                raise RuntimeError(f'{error.get("code", "API_ERROR")}: {error.get("message", "unknown")}')
            return message
        raise TimeoutError(f"Request {rid} timed out")

def main():
    OUT.mkdir(parents=True, exist_ok=True)
    report = {
        "phase": "6F-C.2",
        "title": "WLDAUD Instrument Trading Schedule Verification",
        "version": "1.00",
        "generated_at_utc": iso_now(),
        "source": "Deriv public WebSocket trading_times endpoint",
        "symbol": SYMBOL,
        "dates_requested_utc": DATES,
        "observed_gap_from_phase6f_c1": OBSERVED_GAP,
        "safety": {
            "authentication": False,
            "account_access": False,
            "trading_operations": "NONE",
            "external_transmission": False,
            "research_data_modified": False,
            "writes_to": "reports/phase6f_c2/ workflow artifact only",
            "archive_merge_approved": False,
            "schedule_interpretation": "EVIDENCE_ONLY; no gap is automatically excused"
        },
        "daily_results": []
    }
    client = Client()
    try:
        client.connect()
        for date in DATES:
            response = client.request({"trading_times": date})
            matches = find_symbol_entries(response)
            item = {
                "date_utc": date,
                "response_error": response.get("error"),
                "symbol_match_count": len(matches),
                "symbol_entries": matches,
                "response_keys": sorted(response.keys())
            }
            report["daily_results"].append(item)
            (OUT / f"trading_times_{date}.json").write_text(
                json.dumps(response, indent=2, sort_keys=True), encoding="utf-8"
            )
            print(f"{date}: WLDAUD matches={len(matches)}", flush=True)
            time.sleep(0.35)
    finally:
        client.close()

    total_matches = sum(x["symbol_match_count"] for x in report["daily_results"])
    entries = {
        item["date_utc"]: item["symbol_entries"][0]["entry"]
        for item in report["daily_results"] if item["symbol_match_count"] == 1
    }
    fri = entries.get("2026-12-04", {})
    sat = entries.get("2026-12-05", {})
    sun = entries.get("2026-12-06", {})
    mon = entries.get("2026-12-07", {})
    friday_close = (fri.get("times", {}).get("close") or [None])[0]
    saturday_closed = (sat.get("times", {}).get("open") or [None])[0] == "--" and (sat.get("times", {}).get("close") or [None])[0] == "--"
    sunday_closed = (sun.get("times", {}).get("open") or [None])[0] == "--" and (sun.get("times", {}).get("close") or [None])[0] == "--"
    monday_open = (mon.get("times", {}).get("open") or [None])[0]
    trading_days = fri.get("trading_days", [])
    gap_matches_schedule = (
        len(entries) == 4 and friday_close == "20:55:00"
        and saturday_closed and sunday_closed and monday_open == "00:00:00"
        and trading_days == ["Mon", "Tue", "Wed", "Thu", "Fri"]
        and OBSERVED_GAP["missing_minutes"] == 3064
    )
    report["schedule_assessment"] = {
        "instrument_name": fri.get("name"),
        "underlying_symbol": fri.get("underlying_symbol"),
        "trading_days": trading_days,
        "friday_close_utc": friday_close,
        "saturday_open_close": [sat.get("times", {}).get("open"), sat.get("times", {}).get("close")],
        "sunday_open_close": [sun.get("times", {}).get("open"), sun.get("times", {}).get("close")],
        "monday_open_utc": monday_open,
        "observed_gap_minutes": OBSERVED_GAP["missing_minutes"],
        "expected_closed_minutes_in_observed_gap": 3064 if gap_matches_schedule else None,
        "gap_schedule_match": gap_matches_schedule,
        "interpretation": "ALL_3064_MISSING_MINUTES_FALL_WITHIN_PUBLISHED_CLOSED_PERIOD" if gap_matches_schedule else "UNRESOLVED_REQUIRES_MANUAL_REVIEW"
    }
    report["summary"] = {
        "dates_queried": len(DATES),
        "dates_with_wldaud_schedule": sum(x["symbol_match_count"] > 0 for x in report["daily_results"]),
        "total_wldaud_schedule_entries": total_matches,
        "schedule_verification_status": "EXPECTED_CLOSED_PERIOD_CONFIRMED" if gap_matches_schedule else ("EVIDENCE_CAPTURED_REQUIRES_REVIEW" if total_matches else "NO_WLDAUD_SCHEDULE_RETURNED"),
        "archive_merge_approved": False
    }
    (OUT / "phase6f_c2_schedule_report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True), encoding="utf-8"
    )
    print(json.dumps(report["summary"], indent=2), flush=True)

if __name__ == "__main__":
    main()
