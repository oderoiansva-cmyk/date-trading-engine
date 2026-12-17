#!/usr/bin/env python3
"""D.A.T.E. Phase 6F-D.3 — targeted historical availability probes.

READ-ONLY public market-data metadata probe. Requests only symbol + time range;
does not transmit archived OHLC, use an account token, trade, or modify archives.
A 24-hour point probe at a target depth is evidence for that window only, not
proof of continuous availability across the full interval.
"""
from __future__ import annotations
import csv, json, os, time
from datetime import datetime, timezone
from pathlib import Path
import websocket

ARCHIVE_ROOT = Path(os.environ.get("DATE_ARCHIVE_ROOT", "../archive/data"))
D2_CSV = Path("reports/phase6f_d2/phase6f_d2_backfill_candidate_selection.csv")
OUT = Path("reports/phase6f_d3")
WS_URL = "wss://api.derivws.com/trading/v1/options/ws/public"
GRANULARITY = 60
WINDOW_SECONDS = 24 * 60 * 60
COUNT = 1440
TARGET_DAYS = (30, 90, 180)
TIMEOUT = 45
RECENT_PAUSE = 0.55
OLD_PAUSE = 2.6
EXPECTED_PER_DAY = 1440

def iso(epoch: int) -> str:
    return datetime.fromtimestamp(int(epoch), timezone.utc).isoformat()

def archive_first_epoch(symbol: str) -> int:
    matches = list(ARCHIVE_ROOT.rglob(f"{symbol}.csv"))
    if not matches:
        raise FileNotFoundError(f"No archived CSV found for selected symbol {symbol}")
    earliest = None
    for path in matches:
        with path.open("r", newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            if not reader.fieldnames or "epoch" not in reader.fieldnames:
                raise ValueError(f"{path}: missing epoch column")
            for row in reader:
                try:
                    e = int(float(row["epoch"]))
                except Exception:
                    continue
                if e > 0 and (earliest is None or e < earliest):
                    earliest = e
    if earliest is None:
        raise ValueError(f"No valid epoch values for {symbol}")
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
        self.ws.send(json.dumps(dict(payload, req_id=rid)))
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
    if not D2_CSV.exists():
        raise FileNotFoundError(f"Required D.2 output missing: {D2_CSV}")
    OUT.mkdir(parents=True, exist_ok=True)
    with D2_CSV.open("r", newline="", encoding="utf-8-sig") as f:
        candidates = list(csv.DictReader(f))
    selected = sorted(r["symbol"] for r in candidates if r.get("selection_wave") == "WAVE_1_FAMILY_REPRESENTATIVE")
    if len(selected) != 7:
        raise RuntimeError(f"Expected 7 Wave 1 family representatives; found {len(selected)}: {selected}")
    items = [{"symbol": s, "archive_first_epoch": archive_first_epoch(s)} for s in selected]
    generated = datetime.now(timezone.utc)
    results, errors = [], []
    server_time = None
    client = Client()
    try:
        client.connect()
        server_time = int(client.request({"time": 1})["time"])
        for item in items:
            sym, base = item["symbol"], item["archive_first_epoch"]
            for days in TARGET_DAYS:
                end = ((base - days * 86400) // GRANULARITY) * GRANULARITY
                start = end - WINDOW_SECONDS
                old_request = start < server_time - 60 * 86400 or end < server_time - 60 * 86400
                record = {
                    **item, "target_days_before_archive": days,
                    "probe_start_epoch": start, "probe_end_epoch": end,
                    "probe_start_utc": iso(start), "probe_end_utc": iso(end),
                    "request_count": COUNT, "expected_minutes": EXPECTED_PER_DAY,
                    "historical_rate_bucket": old_request
                }
                try:
                    response = client.request({
                        "ticks_history": sym, "style": "candles",
                        "granularity": GRANULARITY, "start": start,
                        "end": end, "count": COUNT
                    })
                    candles = response.get("candles", [])
                    epochs, malformed = [], 0
                    for candle in candles:
                        try:
                            epoch = int(candle["epoch"])
                            if epoch > 0: epochs.append(epoch)
                            else: malformed += 1
                        except Exception:
                            malformed += 1
                    unique = sorted(set(epochs))
                    intervals = [unique[i] - unique[i-1] for i in range(1, len(unique))]
                    gaps = sum(max(0, (interval // GRANULARITY) - 1) for interval in intervals)
                    full_day = bool(
                        len(unique) == EXPECTED_PER_DAY and
                        unique[0] <= start + GRANULARITY and
                        unique[-1] >= end - GRANULARITY and
                        all(v == GRANULARITY for v in intervals)
                    )
                    record.update({
                        "status": "DATA_RETURNED" if unique else "EMPTY_RESPONSE",
                        "candles_returned": len(candles),
                        "valid_timestamps": len(epochs),
                        "unique_timestamps": len(unique),
                        "duplicate_timestamps": len(epochs) - len(set(epochs)),
                        "malformed_candles": malformed,
                        "coverage_pct_of_1440": round(100 * len(unique) / EXPECTED_PER_DAY, 4),
                        "missing_minute_intervals": gaps,
                        "first_returned_utc": iso(unique[0]) if unique else None,
                        "last_returned_utc": iso(unique[-1]) if unique else None,
                        "min_interval_seconds": min(intervals) if intervals else None,
                        "max_interval_seconds": max(intervals) if intervals else None,
                        "full_day_coverage": full_day,
                        "response_message_type": response.get("msg_type")
                    })
                except Exception as exc:
                    record.update({"status": "REQUEST_ERROR", "error": str(exc)})
                    errors.append({"symbol": sym, "target_days": days, "error": str(exc)})
                results.append(record)
                print(f'{sym} {days}d: {record["status"]} rows={record.get("candles_returned", 0)} full_day={record.get("full_day_coverage", False)}', flush=True)
                time.sleep(OLD_PAUSE if old_request else RECENT_PAUSE)
    finally:
        client.close()

    csv_path = OUT / "phase6f_d3_availability_probes.csv"
    fields = list(dict.fromkeys(k for row in results for k in row))
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(results)
    counts = {}
    for row in results:
        bucket = counts.setdefault(str(row["target_days_before_archive"]), {
            "DATA_RETURNED": 0, "EMPTY_RESPONSE": 0, "REQUEST_ERROR": 0,
            "full_day_coverage": 0, "partial_data": 0
        })
        bucket[row["status"]] += 1
        if row.get("full_day_coverage"): bucket["full_day_coverage"] += 1
        if row["status"] == "DATA_RETURNED" and not row.get("full_day_coverage"): bucket["partial_data"] += 1
    summary = {
        "project": "D.A.T.E.", "phase": "6F-D.3",
        "title": "Targeted Historical Availability Probes", "version": "1.00",
        "generated_at_utc": generated.isoformat(),
        "server_time_utc": iso(server_time) if server_time else None,
        "selected_symbols": selected, "symbols_probed": len(selected),
        "probe_requests": len(results), "targets_days_before_archive": list(TARGET_DAYS),
        "window_per_probe_hours": 24, "counts_by_target": counts,
        "errors": errors,
        "interpretation": {
            "DATA_RETURNED": "At least one candle was returned for the sampled 24-hour window.",
            "full_day_coverage": "Exactly 1,440 unique one-minute timestamps with exact 60-second spacing and expected boundaries.",
            "limitation": "Point-in-time sampled windows do not establish uninterrupted availability between the archive start and each target depth."
        },
        "safety": {
            "read_only": True, "public_market_data_only": True,
            "authentication": False, "trading_operations": "NONE",
            "archive_modified": False, "archived_OHLC_transmitted": False,
            "request_payload_scope": "Symbol and requested time boundaries only; returned candles are summarised locally."
        },
        "output_csv": csv_path.name
    }
    (OUT / "phase6f_d3_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2), flush=True)
    if errors:
        raise RuntimeError(f"{len(errors)} availability requests failed; inspect uploaded report")

if __name__ == "__main__":
    main()
