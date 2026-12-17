#!/usr/bin/env python3
"""D.A.T.E. Phase 7G — frozen RB100 reversal holdout validation.

This runner intentionally reads the reserved final 20% only when explicitly
dispatched after protocol/code review. Read-only; no trading or transmission.
"""
import csv
import hashlib
import json
import math
import os
import statistics
from datetime import datetime, timezone
from pathlib import Path

ARCHIVE = Path(os.environ.get("PHASE7G_ARCHIVE", "research-data"))
INV_DIR = Path(os.environ.get("PHASE7G_INPUT", "input/phase6f_d1"))
OUT = Path(os.environ.get("PHASE7G_OUTPUT", "reports/phase7g"))
OUT.mkdir(parents=True, exist_ok=True)

SYMBOL = "RB100"
ARCHIVE_COMMIT = "780a3b43f4b05618d14bbd33e510fd55adcc221b"
PROTOCOL_COMMIT = "f02d94dd338083793f6adfece851e297a3b951df"
LOOKBACK = 20
EVENT_GAP = 60
HORIZONS = [5, 15]
MIN_EVENTS = 25
ALPHA = 0.05


def exact_two_sided_binomial(k, n):
    if n <= 0:
        return None
    probs = [math.comb(n, j) * (0.5 ** n) for j in range(n + 1)]
    pk = probs[k]
    return min(1.0, sum(p for p in probs if p <= pk + 1e-15))


def wilson(k, n, z=1.959963984540054):
    if n <= 0:
        return None, None
    p = k / n
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return 100 * (centre - half), 100 * (centre + half)


def holm(rows):
    eligible = [r for r in rows if r["raw_p_value_two_sided"] is not None]
    eligible.sort(key=lambda r: r["raw_p_value_two_sided"])
    running = 0.0
    m = len(eligible)
    for rank, row in enumerate(eligible):
        running = max(running, min(1.0, (m - rank) * row["raw_p_value_two_sided"]))
        row["holm_adjusted_p_value"] = running
    for row in rows:
        row.setdefault("holm_adjusted_p_value", None)
        row["holm_significant_05"] = (
            row["holm_adjusted_p_value"] is not None
            and row["holm_adjusted_p_value"] < ALPHA
        )


def write_csv(path, rows, empty_fieldnames=None):
    if rows:
        fieldnames = list(rows[0].keys())
    elif empty_fieldnames:
        fieldnames = empty_fieldnames
    else:
        raise ValueError(f"Refusing to write empty required report without a schema: {path}")
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


inventory_files = list(INV_DIR.rglob("phase6f_symbol_collection_plan.csv"))
if len(inventory_files) != 1:
    raise RuntimeError(f"Expected exactly one frozen D.1 inventory; found {len(inventory_files)}")
with inventory_files[0].open(newline="", encoding="utf-8-sig") as handle:
    inventory_rows = {r["symbol"]: r for r in csv.DictReader(handle)}
if SYMBOL not in inventory_rows:
    raise RuntimeError("RB100 missing from frozen D.1 inventory")
meta = inventory_rows[SYMBOL]

# Verify the exact immutable source file before parsing any holdout outcome.
source = ARCHIVE / "data" / "2026-12" / f"{SYMBOL}.csv"
if not source.is_file():
    raise FileNotFoundError(source)
source_digest = hashlib.sha256(source.read_bytes()).hexdigest()
expected_digest = json.loads(meta["source_sha256"])[0]
if source_digest != expected_digest:
    raise RuntimeError("RB100 archive SHA-256 does not match frozen D.1 inventory")

prefix_count = int(meta["prefix_records_analysed"])
holdout_count_expected = int(meta["reserved_final_20pct_records_not_parsed"])
if prefix_count <= LOOKBACK or holdout_count_expected < 0:
    raise RuntimeError("Frozen inventory counts are inconsistent with the preregistered protocol")

bars = []
with source.open(newline="", encoding="utf-8-sig") as handle:
    reader = csv.DictReader(handle)
    required = {"epoch", "open", "high", "low", "close"}
    if not required.issubset(set(reader.fieldnames or [])):
        raise RuntimeError("RB100 archive OHLC schema mismatch")
    for row_index, row in enumerate(reader):
        raw_epoch = float(row["epoch"])
        if not math.isfinite(raw_epoch) or not raw_epoch.is_integer():
            raise RuntimeError(f"Invalid epoch value at source row {row_index}")
        values = (
            int(raw_epoch),
            float(row["open"]),
            float(row["high"]),
            float(row["low"]),
            float(row["close"]),
        )
        epoch, opn, high, low, close = values
        if not all(math.isfinite(v) for v in values[1:]):
            raise RuntimeError(f"Non-finite OHLC at source row {row_index}")
        if min(opn, high, low, close) <= 0 or high < max(opn, close) or low > min(opn, close):
            raise RuntimeError(f"Invalid OHLC relationship at source row {row_index}")
        bars.append(values)

if len(bars) != prefix_count + holdout_count_expected:
    raise RuntimeError(
        f"Source row count mismatch: got {len(bars)}, expected "
        f"{prefix_count + holdout_count_expected}"
    )
if any(bars[i][0] <= bars[i - 1][0] for i in range(1, len(bars))):
    raise RuntimeError("RB100 timestamps are duplicated or out of chronological order")
if any(bars[i][0] - bars[i - 1][0] != 60 for i in range(1, len(bars))):
    raise RuntimeError("RB100 archive is not exactly continuous at one-minute intervals")

# The prefix is used only to establish the frozen boundary and is never used
# as a signal or outcome. The holdout starts at the exact inventory row count.
holdout = bars[prefix_count:]
if len(holdout) != holdout_count_expected:
    raise RuntimeError("Holdout suffix count mismatch")

events = []
last_selected_index = -10**9
# i is relative to holdout. The first 20 holdout bars are lookback-only.
# Require a complete 60-bar future path for every selected event.
for i in range(LOOKBACK, len(holdout) - EVENT_GAP):
    prior = holdout[i - LOOKBACK:i]
    prior_high = max(b[2] for b in prior)
    prior_low = min(b[3] for b in prior)
    entry_close = holdout[i][4]
    direction = 1 if entry_close > prior_high else (-1 if entry_close < prior_low else 0)
    if direction == 0 or i - last_selected_index <= EVENT_GAP:
        continue

    event = {
        "symbol": SYMBOL,
        "holdout_row_index_zero_based": prefix_count + i,
        "holdout_relative_index_zero_based": i,
        "signal_epoch": holdout[i][0],
        "breakout_direction": "LONG" if direction == 1 else "SHORT",
        "reversal_direction": "SHORT" if direction == 1 else "LONG",
        "entry_reference_close": entry_close,
        "prior_20_high": prior_high,
        "prior_20_low": prior_low,
    }
    for horizon in HORIZONS:
        future_close = holdout[i + horizon][4]
        signed_return = (
            (entry_close - future_close) / entry_close * 100
            if direction == 1
            else (future_close - entry_close) / entry_close * 100
        )
        event[f"reversal_signed_return_{horizon}bar_pct"] = signed_return
        event[f"reversal_outcome_{horizon}bar"] = (
            "WIN" if signed_return > 0 else ("LOSS" if signed_return < 0 else "ZERO")
        )
    events.append(event)
    last_selected_index = i

summary = []
for horizon in HORIZONS:
    values = [e[f"reversal_signed_return_{horizon}bar_pct"] for e in events]
    n = len(values)
    wins = sum(v > 0 for v in values)
    losses = sum(v < 0 for v in values)
    zeros = sum(v == 0 for v in values)
    ci_low, ci_high = wilson(wins, n)
    p_value = exact_two_sided_binomial(wins, n) if n >= MIN_EVENTS else None
    summary.append({
        "symbol": SYMBOL,
        "horizon_bars": horizon,
        "event_count": n,
        "wins": wins,
        "losses": losses,
        "zero_outcomes": zeros,
        "win_rate_pct": 100 * wins / n if n else None,
        "wilson_95_low_pct": ci_low,
        "wilson_95_high_pct": ci_high,
        "mean_gross_signed_return_pct": statistics.mean(values) if values else None,
        "median_gross_signed_return_pct": statistics.median(values) if values else None,
        "raw_p_value_two_sided": p_value,
        "holm_adjusted_p_value": None,
        "holm_significant_05": False,
        "minimum_event_requirement_met": n >= MIN_EVENTS,
        "test_status": "TESTED" if p_value is not None else "INSUFFICIENT_EVENTS",
    })
holm(summary)

if len(events) < MIN_EVENTS:
    decision = "INCONCLUSIVE — INSUFFICIENT HOLDOUT EVENTS"
else:
    passed = any(
        r["holm_adjusted_p_value"] is not None
        and r["holm_adjusted_p_value"] < ALPHA
        and r["win_rate_pct"] is not None
        and r["win_rate_pct"] > 50
        and r["wilson_95_low_pct"] is not None
        and r["wilson_95_low_pct"] > 50
        for r in summary
    )
    decision = "STATISTICAL HOLDOUT PASS — GROSS ONLY" if passed else "NOT VALIDATED"

integrity = [{
    "symbol": SYMBOL,
    "archive_commit": ARCHIVE_COMMIT,
    "protocol_commit": PROTOCOL_COMMIT,
    "source_sha256": source_digest,
    "source_rows_total": len(bars),
    "prefix_rows_excluded_from_outcomes": prefix_count,
    "holdout_rows_read": len(holdout),
    "holdout_first_source_row_zero_based": prefix_count,
    "holdout_last_source_row_zero_based": len(bars) - 1,
    "holdout_first_epoch": holdout[0][0] if holdout else None,
    "holdout_last_epoch": holdout[-1][0] if holdout else None,
    "timestamp_order_verified": True,
    "exact_60_second_intervals_verified": True,
    "ohlc_integrity_verified": True,
    "prefix_used_only_for_boundary_not_events_or_outcomes": True,
    "archive_modified": False,
    "trading_operations": "NONE",
    "authentication": False,
    "external_transmission": False,
}]

event_fields = [
    "symbol", "holdout_row_index_zero_based", "holdout_relative_index_zero_based",
    "signal_epoch", "breakout_direction", "reversal_direction", "entry_reference_close",
    "prior_20_high", "prior_20_low",
    "reversal_signed_return_5bar_pct", "reversal_outcome_5bar",
    "reversal_signed_return_15bar_pct", "reversal_outcome_15bar",
]
write_csv(OUT / "phase7g_holdout_events.csv", events, event_fields)
write_csv(OUT / "phase7g_holdout_horizon_summary.csv", summary)
write_csv(OUT / "phase7g_holdout_integrity.csv", integrity)

report = {
    "project": "D.A.T.E.",
    "phase": "7G — Untouched RB100 Holdout Validation",
    "generated_utc": datetime.now(timezone.utc).isoformat(),
    "protocol_status": "FROZEN",
    "protocol_commit": PROTOCOL_COMMIT,
    "archive_commit": ARCHIVE_COMMIT,
    "symbol": SYMBOL,
    "holdout_was_read": True,
    "holdout_event_count": len(events),
    "predeclared_horizons_bars": HORIZONS,
    "test_family_size": len(HORIZONS),
    "minimum_events": MIN_EVENTS,
    "decision": decision,
    "horizon_results": summary,
    "cost_status": "NOT MODELLED — OHLC data do not establish executable costs",
    "profitability_established": False,
    "deployment_status": "NOT AUTHORIZED",
    "data_policy": {
        "first_80_percent_used_only_for_fixed_boundary_and_lookback_exclusion": True,
        "no_discovery_prefix_rows_used_as_events_or_outcomes": True,
        "reserved_final_20_percent_used_once_for_frozen_test": True,
        "archive_modified": False,
    },
    "safety": {
        "read_only": True,
        "trading_operations": "NONE",
        "authentication": False,
        "external_transmission": False,
    },
}
(OUT / "phase7g_summary.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
print(json.dumps(report, indent=2))
