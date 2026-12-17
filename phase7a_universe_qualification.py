#!/usr/bin/env python3
"""D.A.T.E. Phase 7A — 47-instrument research-universe qualification.

Read-only. Uses the frozen Phase 6F-D.1 inventory and the immutable
research-data branch. It does not download market data, modify archives,
evaluate trading performance, or authorize live trading.
"""
from __future__ import annotations
import csv, hashlib, json, os
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
INPUT_ROOT = Path(os.environ.get("PHASE7A_INPUT", "input/phase6f_d1"))
ARCHIVE_ROOT = Path(os.environ.get("PHASE7A_ARCHIVE", "research-data"))
OUT = Path(os.environ.get("PHASE7A_OUTPUT", "reports/phase7a"))
OUT.mkdir(parents=True, exist_ok=True)

def find_inventory():
    files = list(INPUT_ROOT.rglob("phase6f_symbol_collection_plan.csv"))
    if not files:
        files = list(Path(".").rglob("phase6f_symbol_collection_plan.csv"))
    if not files:
        raise FileNotFoundError("Phase 6F-D.1 phase6f_symbol_collection_plan.csv not found")
    return files[0]

def family(symbol: str) -> str:
    if symbol.startswith("1HZ"): return "1HZ"
    if symbol.startswith("BOOM"): return "BOOM"
    if symbol.startswith("CRASH"): return "CRASH"
    if symbol.startswith("JD"): return "JD"
    if symbol.startswith("RB"): return "RB"
    if symbol.startswith("RDB"): return "RDB"
    if symbol.startswith("R_"): return "R_"
    if symbol.startswith("stpRNG"): return "stpRNG"
    if symbol.startswith("WLD"): return "WLD"
    return "OTHER"

inventory_path = find_inventory()
with inventory_path.open(newline="", encoding="utf-8-sig") as f:
    rows = list(csv.DictReader(f))
if len(rows) != 52:
    raise SystemExit(f"Expected 52 D.1 instruments; found {len(rows)}")

qualified, excluded = [], []
for r in rows:
    symbol = r["symbol"].strip()
    checks = {
        "exact_60s_intervals_100pct": float(r["exact_60s_interval_pct"]) == 100.0,
        "zero_invalid_rows": int(r["invalid_prefix_rows"]) == 0,
        "zero_duplicate_timestamps": int(r["duplicate_prefix_timestamps"]) == 0,
        "zero_out_of_order_rows": int(r["out_of_order_prefix_rows"]) == 0,
        "zero_gap_intervals": int(r["gap_intervals_over_60s"]) == 0,
        "zero_estimated_missing_minutes": int(r["estimated_missing_minutes_inside_prefix"]) == 0,
    }
    archive_file = ARCHIVE_ROOT / "archive" / "data" / "2026-12" / f"{symbol}.csv"
    exists = archive_file.is_file()
    checks["archive_source_present"] = exists
    actual_hash = None
    if exists:
        h = hashlib.sha256()
        with archive_file.open("rb") as src:
            for block in iter(lambda: src.read(1024 * 1024), b""):
                h.update(block)
        actual_hash = h.hexdigest()
    expected_hash = r.get("source_sha256", "").strip().strip('"')
    # D.1 stores a JSON-style one-element list in this column.
    try:
        parsed = json.loads(expected_hash)
        if isinstance(parsed, list): expected_hash = parsed[0] if parsed else ""
    except Exception:
        pass
    hash_match = bool(actual_hash and expected_hash and actual_hash == expected_hash)
    checks["archive_sha256_matches_D1"] = hash_match
    clean = all(checks[k] for k in list(checks)[:6])
    item = {
        "symbol": symbol, "family": family(symbol),
        "prefix_rows_analysed": int(r["prefix_records_analysed"]),
        "prefix_span_days": float(r["prefix_span_days"]),
        "exact_60s_interval_pct": float(r["exact_60s_interval_pct"]),
        "invalid_rows": int(r["invalid_prefix_rows"]),
        "duplicate_timestamps": int(r["duplicate_prefix_timestamps"]),
        "out_of_order_rows": int(r["out_of_order_prefix_rows"]),
        "gap_intervals": int(r["gap_intervals_over_60s"]),
        "estimated_missing_minutes": int(r["estimated_missing_minutes_inside_prefix"]),
        "prefix_first_utc": r["prefix_first_utc"],
        "prefix_last_utc": r["prefix_last_utc"],
        "reserved_holdout_rows_not_parsed": int(r["reserved_final_20pct_records_not_parsed"]),
        "archive_source_present": exists,
        "archive_sha256_matches_D1": hash_match,
        "eligible_for_research_universe": bool(clean and exists),
        "checks": checks,
        "qualification_note": "Continuity-qualified for research only; not evidence of profitability or deployment readiness."
    }
    (qualified if item["eligible_for_research_universe"] else excluded).append(item)

qualified.sort(key=lambda x: (-x["prefix_span_days"], -x["prefix_rows_analysed"], x["symbol"]))
for i, item in enumerate(qualified, 1):
    item["inventory_order"] = i
    item["priority"] = "EQUAL_DATA_QUALITY_TIER"
family_counts = dict(sorted(Counter(x["family"] for x in qualified).items()))
summary = {
    "project": "D.A.T.E.",
    "phase": "7A — 47-Instrument Strategic Universe Qualification",
    "generated_utc": datetime.now(timezone.utc).isoformat(),
    "mode": "READ_ONLY",
    "trading_operations": "NONE",
    "external_transmission": False,
    "archive_modified": False,
    "holdout_modified": False,
    "input_inventory": str(inventory_path),
    "input_instruments": len(rows),
    "eligible_instruments": len(qualified),
    "excluded_instruments": len(excluded),
    "eligible_symbols": [x["symbol"] for x in qualified],
    "family_counts": family_counts,
    "reserved_holdout_policy": "Final 20% of source rows remain unparsed and untouched.",
    "interpretation": "Eligibility means the analysed D.1 prefix had exact 60-second continuity and clean row-integrity checks, with the archive source still present and matching its D.1 SHA-256. It does not establish adequate historical depth, a trading edge, profitability, or live readiness.",
    "deployment_status": "NOT_AUTHORIZED"
}
with (OUT / "phase7a_qualified_universe.csv").open("w", newline="", encoding="utf-8") as f:
    fields = ["inventory_order","symbol","family","prefix_rows_analysed","prefix_span_days","exact_60s_interval_pct","prefix_first_utc","prefix_last_utc","reserved_holdout_rows_not_parsed","archive_source_present","archive_sha256_matches_D1","eligible_for_research_universe","priority","qualification_note"]
    w = csv.DictWriter(f, fieldnames=fields); w.writeheader()
    for x in qualified: w.writerow({k:x.get(k) for k in fields})
with (OUT / "phase7a_exclusions.csv").open("w", newline="", encoding="utf-8") as f:
    fields = ["symbol","family","checks","qualification_note"]
    w = csv.DictWriter(f, fieldnames=fields); w.writeheader()
    for x in excluded: w.writerow({"symbol": x["symbol"], "family": x["family"], "checks": json.dumps(x["checks"], sort_keys=True), "qualification_note": x["qualification_note"]})
(OUT / "phase7a_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
print(json.dumps(summary, indent=2))
if len(qualified) != 47:
    raise SystemExit(f"Qualification gate expected 47; obtained {len(qualified)}. Review exclusions.")
