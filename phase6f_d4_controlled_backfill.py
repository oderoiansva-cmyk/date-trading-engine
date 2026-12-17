#!/usr/bin/env python3
"""D.A.T.E. Phase 6F-D.4 — controlled Wave 1 M1 backfill batch.

Public historical candles only. Writes candidate files to the workflow artifact
staging directory. Never writes to research-data, never authenticates, never trades.
"""
from __future__ import annotations
import csv, json, math, os, time
from datetime import datetime, timezone
from pathlib import Path
import websocket

ARCHIVE_ROOT = Path(os.environ.get("DATE_ARCHIVE_ROOT", "../archive/data"))
PLAN = Path("reports/phase6f/phase6f_symbol_collection_plan.csv")
OUT = Path("reports/phase6f_d4")
STAGING = OUT / "staging"
WS_URL = "wss://api.derivws.com/trading/v1/options/ws/public"
GRANULARITY = 60
CHUNK_CANDLES = 1440
TIMEOUT = 45
PAUSE = 0.65
WAVE1 = ["BOOM100", "CRASH100", "JD10", "RB100", "RDBEAR", "R_10", "stpRNG"]

def iso(epoch):
    return datetime.fromtimestamp(int(epoch), timezone.utc).isoformat()

def first_epoch(symbol):
    paths = sorted(ARCHIVE_ROOT.rglob(f"{symbol}.csv"))
    if not paths:
        raise FileNotFoundError(f"No baseline CSV found for {symbol}")
    values = []
    for path in paths:
        with path.open("r", newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            if not reader.fieldnames or "epoch" not in reader.fieldnames:
                raise ValueError(f"{path}: missing epoch column")
            for row in reader:
                try:
                    e = int(float(row["epoch"]))
                    if e > 0: values.append(e)
                except Exception:
                    continue
    if not values: raise ValueError(f"No valid baseline epochs for {symbol}")
    return min(values)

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
            if msg.get("req_id") != rid: continue
            if msg.get("error"):
                e = msg["error"]
                raise RuntimeError(f'{e.get("code","API_ERROR")}: {e.get("message","unknown")}')
            return msg
        raise TimeoutError(f"request {rid} timed out")

def main():
    if not PLAN.exists(): raise FileNotFoundError(f"Missing D.1 inventory: {PLAN}")
    STAGING.mkdir(parents=True, exist_ok=True)
    with PLAN.open("r", newline="", encoding="utf-8-sig") as f:
        plan_rows = {r["symbol"]: r for r in csv.DictReader(f)}
    missing = sorted(set(WAVE1) - set(plan_rows))
    if missing: raise RuntimeError(f"Wave 1 symbols missing from D.1 plan: {missing}")

    client = Client()
    results = []
    generated = datetime.now(timezone.utc)
    try:
        client.connect()
        server_time = int(client.request({"time": 1})["time"])
        for symbol in WAVE1:
            baseline = first_epoch(symbol)
            target_minutes = int(plan_rows[symbol]["additional_minutes_to_30d"])
            if target_minutes <= 0: raise ValueError(f"Invalid 30-day deficit for {symbol}: {target_minutes}")
            start = baseline - target_minutes * GRANULARITY
            end = baseline - GRANULARITY
            if start % GRANULARITY or baseline % GRANULARITY:
                raise ValueError(f"Non-minute-aligned baseline boundary for {symbol}")
            rows, chunks, errors = [], [], []
            cursor = start
            while cursor <= end:
                remaining = ((end - cursor) // GRANULARITY) + 1
                count = min(CHUNK_CANDLES, remaining)
                chunk_end = cursor + (count - 1) * GRANULARITY
                try:
                    response = client.request({
                        "ticks_history": symbol, "style": "candles",
                        "granularity": GRANULARITY, "start": cursor,
                        "end": chunk_end, "count": count
                    })
                    raw = response.get("candles", [])
                    chunk_rows = []
                    for c in raw:
                        epoch = int(c["epoch"])
                        vals = {k: float(c[k]) for k in ("open", "high", "low", "close")}
                        if epoch <= 0 or epoch % GRANULARITY:
                            raise ValueError(f"invalid timestamp {epoch}")
                        if not all(math.isfinite(v) and v > 0 for v in vals.values()):
                            raise ValueError(f"invalid OHLC at {epoch}")
                        if vals["high"] < max(vals["open"], vals["close"], vals["low"]) or vals["low"] > min(vals["open"], vals["close"], vals["high"]):
                            raise ValueError(f"OHLC relationship failure at {epoch}")
                        if epoch < cursor or epoch > chunk_end or epoch >= baseline:
                            raise ValueError(f"candle outside pre-baseline request at {epoch}")
                        if epoch + GRANULARITY <= server_time:
                            chunk_rows.append({"symbol": symbol, "epoch": epoch, **vals})
                    chunk_rows.sort(key=lambda x: x["epoch"])
                    chunks.append({
                        "request_start_utc": iso(cursor), "request_end_utc": iso(chunk_end),
                        "requested_candles": count, "returned_raw": len(raw),
                        "valid_completed": len(chunk_rows),
                        "first_epoch": chunk_rows[0]["epoch"] if chunk_rows else None,
                        "last_epoch": chunk_rows[-1]["epoch"] if chunk_rows else None
                    })
                    rows.extend(chunk_rows)
                except Exception as exc:
                    errors.append({"request_start_utc": iso(cursor), "request_end_utc": iso(chunk_end), "error": str(exc)})
                cursor = chunk_end + GRANULARITY
                time.sleep(PAUSE)

            counts = {}
            for row in rows: counts[row["epoch"]] = counts.get(row["epoch"], 0) + 1
            duplicates = sum(n - 1 for n in counts.values() if n > 1)
            unique = sorted((r for r in rows if counts[r["epoch"]] == 1), key=lambda r: r["epoch"])
            observed = [r["epoch"] for r in unique]
            expected = list(range(start, end + GRANULARITY, GRANULARITY))
            observed_set = set(observed)
            expected_set = set(expected)
            missing_epochs = sorted(expected_set - observed_set)
            outside_count = sum(1 for e in counts if e not in expected_set)
            intervals = [observed[i] - observed[i-1] for i in range(1, len(observed))]
            irregular = sum(1 for delta in intervals if delta != GRANULARITY)
            pass_gate = (
                not errors and duplicates == 0 and outside_count == 0 and
                not missing_epochs and irregular == 0 and len(unique) == target_minutes
            )
            path = STAGING / f"{symbol}_M1_backfill_candidate.csv"
            with path.open("w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=["symbol", "epoch", "open", "high", "low", "close"])
                writer.writeheader()
                writer.writerows(unique)
            result = {
                "symbol": symbol, "status": "PASS" if pass_gate else "REVIEW_REQUIRED",
                "baseline_first_epoch": baseline, "baseline_first_utc": iso(baseline),
                "target_backfill_minutes": target_minutes,
                "candidate_start_utc": iso(start), "candidate_end_utc": iso(end),
                "expected_rows": target_minutes, "returned_raw_rows": sum(c["returned_raw"] for c in chunks),
                "valid_rows_before_deduplication": len(rows), "unique_candidate_rows": len(unique),
                "duplicate_rows": duplicates, "missing_expected_minutes": len(missing_epochs),
                "outside_window_timestamps": outside_count, "irregular_intervals": irregular,
                "first_candidate_utc": iso(observed[0]) if observed else None,
                "last_candidate_utc": iso(observed[-1]) if observed else None,
                "first_missing_utc": iso(missing_epochs[0]) if missing_epochs else None,
                "request_errors": errors, "chunks": chunks, "candidate_file": str(path)
            }
            results.append(result)
            print(f'{symbol}: {result["status"]} rows={len(unique)}/{target_minutes} missing={len(missing_epochs)} dup={duplicates} irregular={irregular}', flush=True)
    finally:
        client.close()

    summary = {
        "project": "D.A.T.E.", "phase": "6F-D.4",
        "title": "Controlled Wave 1 Historical Backfill Batch", "version": "1.00",
        "generated_at_utc": generated.isoformat(),
        "server_time_utc": iso(server_time),
        "symbols_selected": WAVE1, "symbols_tested": len(WAVE1),
        "symbols_passed": sum(x["status"] == "PASS" for x in results),
        "symbols_requiring_review": sum(x["status"] != "PASS" for x in results),
        "candidate_rows": sum(x["unique_candidate_rows"] for x in results),
        "symbols": results,
        "safety": {
            "read_only": True, "public_market_data_only": True,
            "authentication": False, "trading_operations": "NONE",
            "research_data_modified": False, "archive_merge_approved": False,
            "writes_to": "reports/phase6f_d4/staging only",
            "archived_OHLC_transmitted": False,
            "collection_scope": "D.1-calculated additional M1 minutes required to reach 30-day total history, Wave 1 representatives only"
        },
        "interpretation": "Candidate files are staging outputs only. PASS means the requested pre-baseline minute sequence was fully returned and passed structural checks; session-aware and archive-collision review is still required before any merge."
    }
    (OUT / "phase6f_d4_collection_report.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"symbols_passed": summary["symbols_passed"], "symbols_requiring_review": summary["symbols_requiring_review"], "candidate_rows": summary["candidate_rows"]}, indent=2), flush=True)
    if summary["symbols_requiring_review"]:
        raise RuntimeError("One or more D.4 symbols require review; no archive merge is permitted")

if __name__ == "__main__":
    main()
