# D.A.T.E. Phase 7G — Hypothesis Freeze & Untouched Holdout Protocol

**Status:** FROZEN — protocol only; holdout execution not yet authorized  
**Freeze date:** 2026-12-17  
**Project:** Deriv Automated Trading Engine (D.A.T.E.)  
**Research mode:** Read-only; no trading, authentication, or external transmission

## 1. Purpose and separation

Phase 7G freezes one exploratory hypothesis before the reserved final 20% of the D.1 archive is accessed. The holdout is a one-time validation set. No rule, symbol, horizon, threshold, exclusion, or pass/fail criterion may be changed after any holdout outcome has been inspected.

The immutable D.1 archive baseline is commit `780a3b43f4b05618d14bbd33e510fd55adcc221b`. The holdout is the per-symbol suffix beginning at row index `prefix_records_analysed` (zero-based) in the corresponding frozen archive CSV. The first 80% prefix is discovery/development data; the reserved final 20% is validation data.

## 2. Frozen hypothesis

**Instrument:** RB100 only.

**Hypothesis:** Following a completed M1 close breakout beyond the preceding 20 completed M1 bars' high or low, the close-to-close return in the opposite direction over the next 5 or 15 completed M1 bars is more often positive than negative.

The hypothesis is exploratory because RB100 was selected after reviewing Phase 7E/7F results. A holdout pass is therefore required and must not be described as proof of a durable or profitable strategy.

## 3. Frozen signal and event construction

1. Use M1 OHLC candles from the pinned D.1 archive only.
2. A signal is evaluated only after a candle is complete.
3. For signal candle index (i), calculate the maximum high and minimum low from exactly the preceding 20 completed candles, indices (i-20) through (i-1).
4. LONG_BREAKOUT if close[i] is strictly greater than that prior 20-bar high.
5. SHORT_BREAKOUT if close[i] is strictly less than that prior 20-bar low.
6. Reversal direction is the opposite of the breakout direction.
7. Conceptual entry reference is close[i]. This is a research reference price, not an executable fill.
8. Reversal signed return at horizon (h) is:
   - LONG_BREAKOUT: ((close[i] - close[i+h]) / close[i] 	imes 100)
   - SHORT_BREAKOUT: ((close[i+h] - close[i]) / close[i] 	imes 100)
9. A reversal win is a strictly positive signed return. Zero is not a win.
10. Selected signal indices must be separated by **more than 60 M1 bars**. The full 60-bar outcome window of a selected event must finish before another event is selected. Apply the same chronological greedy selection used in Phase 7E/7F.
11. The first 20 holdout candles may serve only as the completed-bar lookback for the first eligible holdout signal. They are not eligible signal candles. No event may begin in the discovery prefix or have its outcome cross from discovery into holdout.
12. Do not add filters, indicators, time-of-day rules, direction filters, stop/target rules, or parameter changes.

## 4. Frozen validation horizons and statistical family

- Primary horizon: **5 M1 bars**.
- Secondary horizon: **15 M1 bars**.
- Both horizons are reported separately and form one predeclared family of two tests.
- For each horizon, use a two-sided exact binomial test of reversal-win probability against 50%.
- Apply Holm family-wise correction across these two RB100 horizon tests. Significance level: 0.05.
- Report event count, wins/losses/zero outcomes, win rate, 95% Wilson interval, mean and median signed return, raw p-value, Holm-adjusted p-value, and the complete event-level results.
- Do not add tests for other instruments, horizons, breakout sides, subperiods, or alternative signal definitions to the confirmatory family. Any such analysis must be clearly labelled exploratory and must not alter the primary decision.

## 5. Minimum information and decision rules

- If fewer than **25 valid non-overlapping RB100 holdout events** are available, classify the result as **INCONCLUSIVE — INSUFFICIENT HOLDOUT EVENTS**. Do not relax the event-spacing rule or extend the holdout.
- A statistical holdout pass requires at least one of the two predeclared horizons to have:
  1. Holm-adjusted p-value below 0.05;
  2. observed reversal win rate above 50%; and
  3. 95% Wilson lower confidence bound above 50%.
- If neither horizon meets all three conditions, classify the hypothesis as **NOT VALIDATED**. Do not tune and rerun against this same holdout.
- A statistical pass is not a profitability pass and does not authorize deployment.

## 6. Costs and execution limitations

The D.1 OHLC archive does not by itself establish executable bid/ask fills, contemporaneous spread, commission, slippage, or latency. Therefore:

- The confirmatory Phase 7G test is explicitly a **gross price-direction test**, not a net-profit test.
- Do not invent or backfill historical transaction costs.
- Before any cost-aware simulation, obtain and freeze the applicable Deriv RB100 contract specifications and a defensible spread/commission/slippage model from independently documented data.
- Cost-aware simulation must use executable-side prices and realistic fills where data permits. If adequate cost data are unavailable, report that net profitability cannot be established.
- No position sizing, leverage, stop-loss, take-profit, compounding, or live execution is authorized by Phase 7G.

## 7. Data integrity and holdout access controls

Before calculating any holdout outcome, the validation runner must:

1. Check out the exact immutable D.1 archive commit above.
2. Verify the original source SHA-256 for RB100 against the frozen D.1 inventory.
3. Verify the D.1 prefix count and holdout suffix count against the inventory.
4. Verify chronological order, one-minute intervals, finite positive OHLC values, and valid OHLC relationships across the file.
5. Use the prefix only to establish the frozen holdout boundary. Use the first 20 holdout candles only as the lookback for the first eligible holdout signal; never use prefix rows as holdout events or holdout outcomes.
6. Record exact holdout row indices and timestamps only as part of the generated validation report, after the protocol freeze.
7. Fail closed on any mismatch. Do not repair, interpolate, deduplicate, or silently drop malformed rows.
8. Keep the archive immutable and do not modify the reserved data.

The validation output must include an integrity report, event-level CSV, horizon summary, and a machine-readable summary. The report must state whether the holdout was read, the exact source commit and SHA-256, and that no trading or external transmission occurred.

## 8. Prohibited actions after freeze

- No changes to signal, lookback, spacing, horizons, direction, test family, significance threshold, minimum event count, or pass criteria.
- No switching to another symbol if RB100 fails.
- No reusing the holdout to optimize a revised hypothesis.
- No claiming the 47 eligible instruments or eight prioritized instruments are profitable based on continuity or descriptive profiling.
- No deployment or live-trading recommendation based solely on a Phase 7G statistical pass.

Any revised hypothesis after a failed or inconclusive holdout requires new, genuinely unseen data and a new preregistration.

## 9. Authorization boundary

This commit freezes the protocol only. It does not itself authorize holdout execution. The next implementation must reproduce this specification exactly and undergo code review against this document before the holdout is opened.

**Deployment status: NOT AUTHORIZED.**  
**Trading operations: NONE.**  
**Authentication: DISABLED.**  
**External transmission: DISABLED.**