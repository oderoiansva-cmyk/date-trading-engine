#!/usr/bin/env python3
"""D.A.T.E. Phase 6F-C.3 — schedule-aware validation of isolated M1 candidates.

Reads only the Phase 6F-C staging CSVs and pilot report. Queries Deriv's public
trading_times endpoint for each UTC date in the candidate window. Writes diagnostics
to reports/phase6f_c3 only. Never modifies research-data or merges candidate data.
"""
import csv
import json
import math
import time
from datetime import datetime, date, timedelta, timezone
from pathlib import Path
import websocket

WS_URL = "wss://api.derivws.com/trading/v1/options/ws/public"
OUT = Path("reports/phase6f_c3")
PILOT_DIR = Path("reports/phase6f_c")
SYMBOLS = ["1HZ100V", "R_100", "WLDAUD"]
GRANULARITY = 60
TIMEOUT = 45
PAUSE = 0.35

def utc_iso(epoch):
    return datetime.fromtimestamp(int(epoch), timezone.utc).isoformat()

def parse_epoch(value):
    return int(float(value))

def parse_hms(value):
    parts = str(value).split(":")
    if len(parts) != 3:
        raise ValueError(f"Invalid schedule time: {value!r}")
    h, m, s = map(int, parts)
    if not (0 <= h <= 23 and 0 <= m <= 59 and 0 <= s <= 59):
        raise ValueError(f"Out-of-range schedule time: {value!r}")
    return h * 3600 + m * 60 + s

def find_symbol_entries(node, symbol, path=()):
    found = []
    if isinstance(node, dict):
        if node.get("symbol") == symbol or node.get("underlying_symbol") == symbol:
            found.append({"hierarchy": list(path), "entry": node})
            return found
        for key, value in node.items():
            found.extend(find_symbol_entries(value, symbol, path + (str(key),)))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            found.extend(find_symbol_entries(value, symbol, path + (f"[{index}]",)))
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

def schedule_minutes(day_text, entry):
    """Return UTC M1 candle epochs allowed by that date's published open/close times.

    The close minute is included: the broker schedule reports the final minute's
    timestamp (e.g. Friday 20:55) as the close boundary in the returned data.
    '--' means the instrument is closed for that UTC date.
    """
    times = entry.get("times") or {}
    opens = times.get("open")
    closes = times.get("close")
    if isinstance(opens, str):
        opens = [opens]
    if isinstance(closes, str):
        closes = [closes]
    if not isinstance(opens, list) or not isinstance(closes, list) or len(opens) != len(closes):
        raise ValueError(f"Unusable open/close arrays: {times!r}")
    midnight = int(datetime.strptime(day_text, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
    allowed = set()
    intervals = []
    for op, cl in zip(opens, closes):
        if op == "--" or cl == "--":
            continue
        start_sec = parse_hms(op)
        end_sec = parse_hms(cl)
        start_epoch = midnight + (start_sec // 60) * 60
        end_epoch = midnight + (end_sec // 60) * 60
        if end_epoch < start_epoch:
            end_epoch += 86400
        intervals.append({"open": op, "close": cl})
        for epoch in range(start_epoch, end_epoch + 1, GRANULARITY):
            allowed.add(epoch)
    return allowed, intervals

def read_candidate(path, symbol, start_epoch, end_epoch, baseline_epoch):
    observed = []
    malformed = []
    with path.open("r", newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        required = {"symbol", "epoch", "open", "high", "low", "close"}
        if not reader.fieldnames or not required.issubset(set(reader.fieldnames)):
            raise ValueError(f"{path}: missing required CSV columns")
        for line_no, row in enumerate(reader, start=2):
            try:
                if row["symbol"] != symbol:
                    raise ValueError(f"symbol field {row['symbol']!r} does not match")
                epoch = parse_epoch(row["epoch"])
                if epoch <= 0 or epoch % GRANULARITY:
                    raise ValueError(f"invalid/non-minute epoch {epoch}")
                vals = {key: float(row[key]) for key in ("open", "high", "low", "close")}
                if not all(math.isfinite(v) and v > 0 for v in vals.values()):
                    raise ValueError("OHLC values must be finite and positive")
                if vals["high"] < max(vals["open"], vals["close"], vals["low"]):
                    raise ValueError("high below another OHLC value")
                if vals["low"] > min(vals["open"], vals["close"], vals["high"]):
                    raise ValueError("low above another OHLC value")
                if epoch < start_epoch or epoch > end_epoch:
                    raise ValueError(f"epoch outside candidate window: {epoch}")
                if epoch >= baseline_epoch:
                    raise ValueError(f"candidate overlaps baseline boundary: {epoch}")
                observed.append(epoch)
            except Exception as exc:
                malformed.append({"line": line_no, "error": str(exc)})
    counts = {}
    for epoch in observed:
        counts[epoch] = counts.get(epoch, 0) + 1
    duplicates = sum(count - 1 for count in counts.values() if count > 1)
    unique = set(counts)
    return observed, unique, duplicates, malformed

def main():
    OUT.mkdir(parents=True, exist_ok=True)
    raw_dir = OUT / "schedule_raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    pilot_path = PILOT_DIR / "phase6f_c_pilot_report.json"
    if not pilot_path.exists():
        raise FileNotFoundError(f"Missing isolated pilot report: {pilot_path}")
    pilot = json.loads(pilot_path.read_text(encoding="utf-8"))
    pilot_symbols = {item["symbol"]: item for item in pilot.get("symbols", [])}
    missing = [s for s in SYMBOLS if s not in pilot_symbols]
    if missing:
        raise ValueError(f"Pilot report missing symbols: {missing}")

    starts = [parse_epoch(pilot_symbols[s]["baseline_first_epoch"]) - 7 * 86400 for s in SYMBOLS]
    ends = [parse_epoch(pilot_symbols[s]["baseline_first_epoch"]) - GRANULARITY for s in SYMBOLS]
    first_day = min(datetime.fromtimestamp(x, timezone.utc).date() for x in starts)
    last_day = max(datetime.fromtimestamp(x, timezone.utc).date() for x in ends)
    dates = []
    current = first_day
    while current <= last_day:
        dates.append(current.isoformat())
        current += timedelta(days=1)

    report = {
        "phase": "6F-C.3",
        "title": "Session-Aware M1 Candidate Validation",
        "version": "1.00",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "schedule_source": "Deriv public trading_times endpoint",
        "schedule_dates_queried_utc": dates,
        "symbols": [],
        "safety": {
            "authentication": False,
            "account_access": False,
            "trading_operations": "NONE",
            "external_transmission": False,
            "research_data_modified": False,
            "writes_to": "reports/phase6f_c3 only",
            "candidate_data_merged": False,
            "archive_merge_approved": False,
            "missing_candles_synthesized": False
        }
    }

    schedule_by_date = {}
    client = Client()
    try:
        client.connect()
        for day_text in dates:
            response = client.request({"trading_times": day_text})
            schedule_by_date[day_text] = response
            (raw_dir / f"trading_times_{day_text}.json").write_text(
                json.dumps(response, indent=2, sort_keys=True), encoding="utf-8"
            )
            time.sleep(PAUSE)
    finally:
        client.close()

    for symbol in SYMBOLS:
        pilot_item = pilot_symbols[symbol]
        baseline = parse_epoch(pilot_item["baseline_first_epoch"])
        start = baseline - 7 * 86400
        end = baseline - GRANULARITY
        candidate_path = PILOT_DIR / "staging" / f"{symbol}_M1_candidate.csv"
        if not candidate_path.exists():
            report["symbols"].append({"symbol": symbol, "status": "REVIEW_REQUIRED",
                                      "error": f"Missing candidate file {candidate_path}"})
            continue
        observed_rows, observed, duplicates, malformed = read_candidate(
            candidate_path, symbol, start, end, baseline
        )
        expected = set()
        daily = []
        schedule_errors = []
        for day_text in dates:
            response = schedule_by_date[day_text]
            matches = find_symbol_entries(response, symbol)
            if len(matches) != 1:
                schedule_errors.append({"date_utc": day_text, "matches": len(matches),
                                        "reason": "schedule entry missing or ambiguous"})
                daily.append({"date_utc": day_text, "match_count": len(matches)})
                continue
            entry = matches[0]["entry"]
            try:
                allowed, intervals = schedule_minutes(day_text, entry)
                expected.update(epoch for epoch in allowed if start <= epoch <= end)
                daily.append({
                    "date_utc": day_text,
                    "match_count": 1,
                    "instrument_name": entry.get("name"),
                    "underlying_symbol": entry.get("underlying_symbol"),
                    "trading_days": entry.get("trading_days"),
                    "times": entry.get("times"),
                    "events": entry.get("events"),
                    "open_intervals": intervals,
                    "expected_minutes_in_candidate_window": sum(1 for epoch in allowed if start <= epoch <= end)
                })
            except Exception as exc:
                schedule_errors.append({"date_utc": day_text, "matches": 1,
                                        "reason": f"unusable schedule: {exc}"})
                daily.append({"date_utc": day_text, "match_count": 1, "schedule_error": str(exc)})

        missing_expected = sorted(expected - observed)
        unexpected_observed = sorted(observed - expected)
        boundary_ok = (
            pilot_item.get("candidate_start_utc") == utc_iso(start)
            and pilot_item.get("candidate_end_utc") == utc_iso(end)
            and all(epoch < baseline for epoch in observed)
            and (not observed or max(observed) < baseline)
        )
        complete_schedule = len(daily) == len(dates) and not schedule_errors
        passed = (
            complete_schedule and duplicates == 0 and not malformed
            and not missing_expected and not unexpected_observed and boundary_ok
        )
        status = "PASS" if passed else "REVIEW_REQUIRED"
        report["symbols"].append({
            "symbol": symbol,
            "status": status,
            "candidate_file": str(candidate_path),
            "candidate_window_start_utc": utc_iso(start),
            "candidate_window_end_utc": utc_iso(end),
            "baseline_first_epoch": baseline,
            "baseline_first_utc": utc_iso(baseline),
            "candidate_rows_raw": len(observed_rows),
            "candidate_rows_unique": len(observed),
            "duplicate_rows": duplicates,
            "malformed_rows": malformed,
            "schedule_dates_expected": len(dates),
            "schedule_dates_resolved": sum(1 for item in daily if item.get("match_count") == 1 and "schedule_error" not in item),
            "schedule_errors": schedule_errors,
            "expected_open_session_minutes": len(expected),
            "observed_candidate_minutes": len(observed),
            "missing_expected_open_minutes": len(missing_expected),
            "unexpected_rows_outside_schedule": len(unexpected_observed),
            "first_missing_expected_utc": utc_iso(missing_expected[0]) if missing_expected else None,
            "last_missing_expected_utc": utc_iso(missing_expected[-1]) if missing_expected else None,
            "first_unexpected_utc": utc_iso(unexpected_observed[0]) if unexpected_observed else None,
            "baseline_boundary_pass": boundary_ok,
            "daily_schedule_evidence": daily,
            "candidate_status": status,
            "merge_approved": False
        })

    report["summary"] = {
        "symbols_tested": len(report["symbols"]),
        "symbols_passed": sum(x.get("status") == "PASS" for x in report["symbols"]),
        "symbols_requiring_review": sum(x.get("status") != "PASS" for x in report["symbols"]),
        "expected_open_session_minutes": sum(x.get("expected_open_session_minutes", 0) for x in report["symbols"]),
        "observed_candidate_minutes": sum(x.get("candidate_rows_unique", 0) for x in report["symbols"]),
        "missing_expected_open_minutes": sum(x.get("missing_expected_open_minutes", 0) for x in report["symbols"]),
        "unexpected_rows_outside_schedule": sum(x.get("unexpected_rows_outside_schedule", 0) for x in report["symbols"]),
        "archive_merge_approved": False
    }
    (OUT / "phase6f_c3_validation_report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True), encoding="utf-8"
    )
    print(json.dumps(report["summary"], indent=2), flush=True)
    for item in report["symbols"]:
        print(f'{item["symbol"]}: {item["status"]}; expected={item.get("expected_open_session_minutes")}; '
              f'observed={item.get("candidate_rows_unique")}; missing={item.get("missing_expected_open_minutes")}; '
              f'unexpected={item.get("unexpected_rows_outside_schedule")}', flush=True)

if __name__ == "__main__":
    main()
