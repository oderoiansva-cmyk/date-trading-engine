# D.A.T.E. — Final Research Stop/Go Charter

**Version:** 1.00  
**Effective phase:** Phase 7I onward  
**Status:** Proposed governance commitment, recorded 2026-12-17  
**Scope:** Current D.A.T.E. historical research programme and current D.1 archive

## 1. Binding objective

D.A.T.E. is a finite evidence-seeking project, not an open-ended search for a strategy. The purpose of the remaining reserve-only research is to determine whether the existing archive contains a credible, independently validated, economically viable trading edge.

The project must accept a negative result. Time already invested, the desire to deploy, or the existence of many instruments is not evidence that a profitable edge exists.

## 2. One final discovery sweep

Phase 7I is the final planned discovery sweep on the current D.1 archive:
- Reserve universe only: `1HZ50V`, `BOOM150N`, `CRASH150N`, `JD10`, `RB200`, `RDBEAR`, `R_75`, `stpRNG3`.
- Discovery data only: first 80% chronological prefix.
- Final 20% remains sealed until a specific candidate and complete validation protocol are frozen.
- Signal families, horizons, event spacing, minimum sample sizes, exclusions, and the full multiple-testing family must be fixed before results are inspected.
- No RB100 re-entry, no recycling its failed holdout, and no adding instruments or tests after seeing results.
- At most one candidate may be nominated from this sweep for independent validation. Candidate selection must account for the entire preregistered test family.

## 3. Mandatory gates

A candidate may proceed only by passing every gate below, in order.

### Gate A — Discovery evidence
- Data integrity, timestamp continuity, OHLC validity, and source hashes pass.
- The predeclared minimum independent/non-overlapping event count is met.
- The candidate's result survives the predeclared family-wise multiple-testing correction (Holm-adjusted p < 0.05).
- Effect direction and magnitude are reported with confidence intervals; results are not selected solely by raw win rate or mean return.
- No material dependence on a tiny number of extreme observations or a single narrow time segment is left unexplained.

If no candidate passes Gate A, the current research programme stops. No new indicators, thresholds, symbols, or discovery rounds are added to the same archive to force a pass.

### Gate B — Untouched independent validation
- Before opening any holdout observations, freeze one candidate, its exact rule, direction, entry/exit reference, horizons, event spacing, minimum sample, exclusions, statistical tests, multiplicity treatment, and pass/fail thresholds.
- The holdout must be genuinely untouched and integrity-verified.
- Minimum sample and statistical power must be assessed before execution. An underpowered or incomplete holdout is INCONCLUSIVE, not a pass.
- The preregistered statistical pass criteria must be met without changing the hypothesis after results are seen.
- A failed or inconclusive holdout ends the current candidate. No tuning or repeated testing on the same holdout.

If no candidate passes Gate B, stop the current programme on the available archive.

### Gate C — Net economic viability
Only a candidate that passes Gate B may enter a separate cost-aware simulation. The model must use verified contract specifications and defensible spread, commission, slippage, execution, and timing assumptions. It must report net expectancy, uncertainty, drawdown, losing streaks, exposure, and sensitivity to plausible cost deterioration.

The candidate must show positive net expectancy after costs with adequate statistical uncertainty controls, acceptable predeclared risk limits, and robustness under conservative cost assumptions. Gross directional significance alone is not profitability.

If Gate C fails, stop the current programme. Do not proceed to live deployment.

## 4. Stop rule and what stopping means

If any mandatory gate fails, or is inconclusive because the archive lacks sufficient evidence, the decision is:

**STOP — NO DEPLOYMENT; FURTHER SEARCH ON THE CURRENT ARCHIVE IS NOT JUSTIFIED.**

This means:
- No further strategy mining, symbol rotation, parameter tuning, or repeated holdout attempts on the current D.1 archive.
- No live or demo execution presented as a workaround for failed evidence.
- No claim that the project is nearly ready for deployment.
- Preserve the reports and archive as a completed research record.
- Reconsideration is permitted only if genuinely new, independently collected historical data become available and a new protocol is preregistered before analysis. New data do not guarantee another research attempt; its value and time cost must first be assessed.

Stopping does not mean the user failed. It means the evidence did not justify spending more scarce time on this approach.

## 5. Deployment remains a separate decision

Passing Gates A–C would establish only a research candidate suitable for a separate deployment-readiness assessment. It would not automatically authorize live trading. Operational reliability, broker rules, risk limits, demo forward testing, monitoring, kill switches, and explicit user approval would still be required.

## 6. Safety

- Research remains read-only until a separately approved simulation stage.
- Trading operations during discovery and validation: NONE.
- Broker authentication: disabled.
- External transmission: disabled.
- Immutable archive and sealed holdout must not be modified.

## 7. Commitment

The Phase 7I sweep is the final planned discovery attempt on the current archive. The mandatory stop/go gates above take precedence over schedule pressure, sunk cost, optimism, and the desire to deploy. A negative or inconclusive result must be accepted without extending the same search indefinitely.
