#!/usr/bin/env python3
"""D.A.T.E. Phase 6F-D.2 — deterministic backfill candidate selection.
READ-ONLY: consumes the D.1 inventory only; does not fetch market data or alter archives.
"""
from __future__ import annotations
import argparse, json
from pathlib import Path
import pandas as pd

PILOT_STAGED = {"1HZ100V", "R_100", "WLDAUD"}
FAMILY_ORDER = ["1HZ", "BOOM", "CRASH", "JD", "RB", "RDBEAR_RDBULL", "R_", "stpRNG", "WLD"]
REPRESENTATIVES = {
    "1HZ": "1HZ100V", "BOOM": "BOOM100", "CRASH": "CRASH100",
    "JD": "JD10", "RB": "RB100", "RDBEAR_RDBULL": "RDBEAR",
    "R_": "R_10", "stpRNG": "stpRNG", "WLD": "WLDAUD",
}

def family(s: str) -> str:
    if s.startswith("1HZ"): return "1HZ"
    if s.startswith("BOOM"): return "BOOM"
    if s.startswith("CRASH"): return "CRASH"
    if s.startswith("WLD"): return "WLD"
    if s.startswith("JD"): return "JD"
    if s.startswith("RB"): return "RB"
    if s.startswith(("RDBEAR", "RDBULL")): return "RDBEAR_RDBULL"
    if s.startswith("R_"): return "R_"
    if s.startswith("stpRNG"): return "stpRNG"
    return "OTHER"

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="reports/phase6f/phase6f_symbol_collection_plan.csv")
    ap.add_argument("--out", default="reports/phase6f_d2")
    args = ap.parse_args()
    src, out = Path(args.input), Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    d = pd.read_csv(src)
    required = {"symbol", "prefix_span_days", "estimated_time_coverage_pct", "gap_intervals_over_60s",
                "invalid_prefix_rows", "duplicate_prefix_timestamps", "out_of_order_prefix_rows",
                "additional_minutes_to_30d", "additional_minutes_to_90d", "additional_minutes_to_180d"}
    missing = required - set(d.columns)
    if missing: raise SystemExit(f"Missing D.1 columns: {sorted(missing)}")
    d["family"] = d.symbol.astype(str).map(family)
    d["pilot_status"] = d.symbol.map(lambda s: "STAGED_PENDING_PR_MERGE" if s in PILOT_STAGED else "NOT_IN_PILOT")
    d["representative_symbol"] = d.family.map(REPRESENTATIVES)
    d["family_representative"] = d.symbol.eq(d.representative_symbol)
    d["data_quality_gate"] = d.apply(
        lambda r: "CLEAN_CONTINUOUS" if int(r.invalid_prefix_rows) == 0 and
        int(r.duplicate_prefix_timestamps) == 0 and int(r.out_of_order_prefix_rows) == 0 and
        int(r.gap_intervals_over_60s) == 0 and float(r.estimated_time_coverage_pct) >= 99.9
        else "SESSION_OR_GAP_REVIEW", axis=1)
    def wave(r):
        if r.pilot_status != "NOT_IN_PILOT": return "PILOT_ALREADY_STAGED_NO_DUPLICATE_COLLECTION"
        if r.family == "WLD": return "DEFERRED_SESSION_AWARE_REVIEW"
        if r.family_representative and r.data_quality_gate == "CLEAN_CONTINUOUS": return "WAVE_1_FAMILY_REPRESENTATIVE"
        if r.data_quality_gate == "CLEAN_CONTINUOUS": return "WAVE_2_FAMILY_EXPANSION"
        return "DEFERRED_GAP_OR_SESSION_REVIEW"
    d["selection_wave"] = d.apply(wave, axis=1)
    d["selection_reason"] = d.apply(lambda r:
        "Existing seven-day pilot candidate; retain staged data and avoid duplicate request"
        if r.pilot_status != "NOT_IN_PILOT" else
        "First clean representative for this instrument family"
        if r.selection_wave == "WAVE_1_FAMILY_REPRESENTATIVE" else
        "Clean continuous candidate; collect after representative validation"
        if r.selection_wave == "WAVE_2_FAMILY_EXPANSION" else
        "Session schedule or internal gaps require separate availability/session audit before collection", axis=1)
    order = {"WAVE_1_FAMILY_REPRESENTATIVE": 1, "PILOT_ALREADY_STAGED_NO_DUPLICATE_COLLECTION": 2,
             "WAVE_2_FAMILY_EXPANSION": 3, "DEFERRED_SESSION_AWARE_REVIEW": 4, "DEFERRED_GAP_OR_SESSION_REVIEW": 5}
    d["wave_order"] = d.selection_wave.map(order)
    d["family_order"] = d.family.map({f: i for i, f in enumerate(FAMILY_ORDER)}).fillna(99)
    d = d.sort_values(["wave_order", "family_order", "symbol"]).drop(columns=["wave_order", "family_order"])
    csv = out / "phase6f_d2_backfill_candidate_selection.csv"
    d.to_csv(csv, index=False)
    report = {
        "project": "D.A.T.E.", "phase": "6F-D.2", "title": "Backfill Candidate Selection", "version": "1.00",
        "execution": "READ_ONLY", "trading_operations": "NONE", "network_calls": 0,
        "external_transmission": False, "archive_modified": False, "source_inventory": src.name,
        "symbols_total": int(len(d)), "families": sorted(d.family.unique().tolist()),
        "wave_counts": d.selection_wave.value_counts().to_dict(),
        "pilot_staged_symbols": sorted(PILOT_STAGED),
        "wave_1_symbols": d.loc[d.selection_wave.eq("WAVE_1_FAMILY_REPRESENTATIVE"), "symbol"].tolist(),
        "policy": {
            "stratification": "One clean representative per family before family expansion",
            "pilot_handling": "Three existing pilot symbols are staged-pending-PR-merge and excluded from duplicate collection",
            "wld_handling": "WLD family deferred for schedule-aware availability review; lower time coverage is not automatically treated as missing tradable data",
            "collection_target": "Backfill toward 30 days first; 90/180-day expansion only after availability and continuity validation",
            "holdout": "D.1 final-20-percent holdout remains untouched"
        },
        "limitations": [
            "D.2 ranks collection candidates; it does not establish broker-side historical availability.",
            "D.1 is a point-in-time inventory and its 30/90/180-day deficits are estimates.",
            "The three pilot symbols are staged on an unmerged PR and are not yet part of research-data baseline."
        ],
        "output_csv": csv.name
    }
    (out / "phase6f_d2_selection_report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))

if __name__ == "__main__":
    main()
