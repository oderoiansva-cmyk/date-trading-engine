# D.A.T.E. Phase 7I — Final Reserve-Only Discovery Protocol

**Version:** 1.00  
**Status:** FROZEN BEFORE EXECUTION  
**Effective:** 2026-12-17  
**Archive baseline:** `780a3b43f4b05618d14bbd33e510fd55adcc221b`  
**Discovery boundary:** first 80% chronological prefix only  
**Finality:** the one and only planned discovery sweep on the current D.1 archive

## 1. Purpose and binding stop rule

This is the final planned discovery sweep on the current D.1 archive. It tests whether the eight Phase 7C reserve instruments contain a candidate worth one separately preregistered untouched validation.

The governing `research/final_research_stop_go_charter.md` is binding. If no candidate meets every Phase 7I discovery gate, the current D.A.T.E. strategy-research programme stops. No further symbol rotation, feature mining, threshold changes, repeated screens, or reuse of the same archive to force a positive result is permitted.

A failed or inconclusive Phase 7I result means: **STOP — NO DEPLOYMENT; FURTHER SEARCH ON THE CURRENT ARCHIVE IS NOT JUSTIFIED.**

## 2. Frozen universe

Reserve instruments only:
- `1HZ50V`
- `BOOM150N`
- `CRASH150N`
- `JD10`
- `RB200`
- `RDBEAR`
- `R_75`
- `stpRNG3`

No primary instrument is included. RB100 is expressly excluded; its Phase 7G hypothesis and holdout remain closed.

## 3. Data boundary and integrity

- Checkout the immutable archive at the exact baseline commit above.
- Use only each instrument's inventory-declared `prefix_records_analysed` first-80% rows.
- Verify source SHA-256 against the frozen D.1 inventory.
- Verify exact prefix row count, strictly increasing epochs, exact 60-second intervals, finite and strictly positive OHLC prices, and OHLC inequalities.
- The inventory SHA-256 is checked against the complete source file as raw bytes; this digest operation does not decode or parse CSV records.
- Do not parse any CSV row at or after the prefix boundary.
- Do not modify the archive or inventory.
- If any reserve instrument fails a frozen integrity/continuity requirement, stop the run as INVALID; do not silently drop or replace it.

## 4. Frozen signal families

All signals are evaluated at the close of completed M1 candle i. At least 20 preceding completed candles must exist. No current/incomplete candle is available in this historical archive.

1. **MOMENTUM_3BAR:** direction +1 if close[i] > close[i-3], -1 if close[i] < close[i-3], otherwise no signal.
2. **ONE_BAR_REVERSAL:** direction -1 if close[i] > open[i], +1 if close[i] < open[i], otherwise no signal.
3. **RANGE_BREAK_20:** direction +1 if close[i] is strictly above the maximum high of candles i-20 through i-1; -1 if strictly below the minimum low over those candles; otherwise no signal.
4. **RANGE_EXPANSION_DIR:** candle direction (close above open = +1; below open = -1) only when the current candle range is strictly greater than 2.0 times the median range of the preceding 20 candles; otherwise no signal.

No alternative thresholds, signal variants, filters, or indicators may be added.

## 5. Event selection and outcome definition

- For each symbol × signal family independently, scan eligible indices chronologically.
- Greedily retain the first signal, then retain a later signal only if its index is more than 60 M1 bars after the previously retained signal.
- Require the complete 60-bar forward outcome window to exist inside the authorized prefix.
- A retained event is counted once and evaluated at all four frozen horizons: 5, 15, 30, and 60 M1 bars.
- Signed return at horizon h is `100 × (close[i+h] / close[i] − 1) × signal_direction`.
- Win = signed return > 0; loss = signed return < 0; exact zero is reported separately and is not a win.
- These are close-to-close research observations, not executable trades or net P/L.

## 6. Statistical family and discovery gates

The complete planned family is fixed at **8 symbols × 4 signal families × 4 horizons = 128 tests**.

For every test with at least 30 selected events:
- Compute a two-sided exact binomial test of win probability = 0.5, excluding exact-zero outcomes from the binomial denominator and reporting zeros separately.
- Compute the 95% Wilson interval for the non-zero win proportion.
- Report mean, median, win/loss/zero counts, and event count.
- Apply Holm step-down family-wise correction across the full 128 planned tests. Tests with fewer than 30 events receive p=1 for correction and are ineligible for nomination.
- Report all 128 test slots; do not omit weak or underpowered cells.

A discovery candidate must satisfy **all** of:
1. Integrity checks pass for all eight reserve instruments.
2. At least 30 non-overlapping events in the nominated symbol × signal × horizon cell.
3. Holm-adjusted p < 0.05 across the full 128-test family.
4. Win proportion > 0.50 and 95% Wilson lower bound > 0.50.
5. Median signed return > 0.
6. Both chronological event halves must independently have a win proportion above 50% and a positive median. Together with the full-sample median requirement above, these predeclared median-based checks prevent a single extreme return or one narrow chronological segment from carrying nomination; report both halves for every Holm-significant cell with at least 30 events.
7. At most one candidate may be nominated. If multiple cells qualify, select the one with the smallest Holm-adjusted p; ties are resolved by higher Wilson lower bound, then higher median return. No post-result discretionary selection.

If no cell meets every condition, the result is **STOP** under the final stop/go charter. If a cell is statistically promising but the first/second-half diagnostics materially contradict, it is not eligible.

## 7. What a pass does and does not mean

A Phase 7I pass is discovery evidence only. It is not independent validation, profitability, or permission to simulate or trade. At most one nominated candidate may proceed to a separately frozen Phase 7J validation protocol. The final 20% must remain untouched until that protocol is reviewed and explicitly authorized.

A Phase 7I failure or inconclusive outcome ends strategy mining on the current D.1 archive. Reconsideration requires genuinely new, independently collected data and a new pre-analysis decision on value and time cost; it is not an automatic extension.

## 8. Safety

- Research is read-only.
- Trading operations: NONE.
- Broker authentication: false.
- External transmission: disabled.
- No order placement, paper trading, or live trading.
- Archive and holdout are immutable.
- Deployment status: NOT AUTHORIZED.

## 9. Protocol freeze

This protocol is frozen before the Phase 7I run. Any implementation discrepancy must cause a failed preflight, not a silent change to the definitions. The run must pin this exact protocol commit and the exact runner commit.
