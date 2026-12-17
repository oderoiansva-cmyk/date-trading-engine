# D.A.T.E. Phase 7H — Research Candidate Reassessment

**Version:** 1.00  
**Status:** Evidence review completed; no candidate promoted  
**Date:** 2026-12-17  
**Mode:** Read-only research governance; no trading, authentication, or external transmission

## 1. Purpose

Phase 7H reassesses the evidence produced by Phases 7D, 7E, 7F, and 7G. It does not re-open or modify the immutable archive, re-run discovery, change any frozen hypothesis, or access any additional holdout observations.

The objective is to decide whether any existing primary-instrument candidate is sufficiently supported to justify a new preregistered validation, and to define a disciplined next research step for the untested reserve instruments.

## 2. Evidence base and data boundaries

All discovery evidence in Phases 7D–7F used only the first 80% chronological prefix of the D.1 archive at commit `780a3b43f4b05618d14bbd33e510fd55adcc221b`. The final 20% was not accessed in those phases.

Phase 7G then opened the reserved suffix solely for the frozen RB100 hypothesis. Its run used the same immutable archive commit and verified the RB100 SHA-256, row count, chronology, timestamp continuity, and OHLC integrity. Phase 7H relies on the completed reports and does not read or transform archive rows.

Evidence artifacts reviewed:
- Phase 7D run `50065440012`, artifact `17121413378`.
- Phase 7E run `50066153301`, artifact `17121799385`.
- Phase 7F run `50066791538`, artifact `17122771714`.
- Phase 7G run `50069028054`, artifact `17124246313`.

## 3. Findings

### 3.1 Phase 7D — broad exploratory discovery

Phase 7D examined eight primary instruments, four signal families, and four forward horizons. It produced 625,332 event observations, many overlapping and therefore not independent.

The cross-symbol 20-bar breakout win rates were approximately 50.25%–51.17% across the four horizons. These small deviations are descriptive only. The broad scan also carried substantial multiple-testing risk and did not model trading costs, execution, risk, or drawdown.

**Disposition:** useful for generating questions, not sufficient to promote a strategy.

### 3.2 Phase 7E — non-overlapping breakout robustness

Phase 7E selected 1,024 non-overlapping breakout events across the eight primary instruments, with a 60-bar spacing rule. It tested up to 32 symbol-by-horizon hypotheses and applied Holm correction.

Only one test survived Holm correction:
- Instrument: RB100
- Horizon: 5 M1 bars
- Breakout-direction wins: 36/109 (33.03%)
- 95% Wilson interval: 24.91%–42.30%
- Mean signed return: +0.013297%; median: -0.012000%
- Holm-adjusted p-value: 0.016161

This is evidence of an unusual short-horizon result in the *opposite* direction to breakout continuation, not evidence for a profitable continuation strategy. The positive mean alongside a negative median also warns that the average was influenced by the distribution's tails.

No other primary-instrument breakout result survived correction.

**Disposition:** RB100 reversal was a hypothesis worth a separately frozen test; no other breakout candidate was promoted.

### 3.3 Phase 7F — reversal assessment

Phase 7F assessed reversal direction across all eight primary instruments and four horizons, applying Holm correction across 32 tests. No result survived correction.

RB100 reversal win rates were descriptively elevated at some horizons, but the assessment reused the discovery prefix and was prompted by the Phase 7E anomaly. It was therefore selection-biased and not independent confirmation.

**Disposition:** no reversal candidate validated in the discovery sample.

### 3.4 Phase 7G — untouched RB100 holdout

The preregistered RB100 reversal hypothesis was tested on 26 non-overlapping holdout events. The minimum event count of 25 was met and the integrity checks passed.

| Horizon | Wins / events | Win rate | 95% Wilson interval | Mean gross signed return | Holm p |
|---|---:|---:|---:|---:|---:|
| 5 bars | 15 / 26 | 57.69% | 38.95%–74.46% | -0.054461% | 1.000 |
| 15 bars | 14 / 26 | 53.85% | 35.46%–71.24% | -0.049963% | 1.000 |

Neither horizon met the frozen statistical pass conditions. Both mean gross signed returns were negative. Costs were not modelled.

**Decision:** RB100 breakout reversal is **NOT VALIDATED**. Do not tune, re-threshold, change horizons, or re-test this same hypothesis against the same holdout.

## 4. Primary instrument disposition

The eight primary instruments were:
`1HZ30V`, `BOOM100`, `CRASH200`, `JD75`, `RB100`, `RDBULL`, `R_50`, and `stpRNG`.

| Instrument | Existing breakout evidence | Reversal assessment | Phase 7H disposition |
|---|---|---|---|
| 1HZ30V | No Holm-significant result | No Holm-significant result | No candidate promoted |
| BOOM100 | No Holm-significant result | No Holm-significant result | No candidate promoted |
| CRASH200 | No Holm-significant result | No Holm-significant result | No candidate promoted |
| JD75 | No Holm-significant result | No Holm-significant result | No candidate promoted |
| RB100 | 5-bar anomaly in breakout-direction scoring (33.03% wins) | Discovery reversal did not survive correction; holdout failed | Hypothesis closed; no re-tuning |
| RDBULL | No Holm-significant result | No Holm-significant result | No candidate promoted |
| R_50 | No Holm-significant result | No Holm-significant result | No candidate promoted |
| stpRNG | No Holm-significant result | No Holm-significant result | No candidate promoted |

This table is limited to the breakout and reversal tests actually performed. It does not establish that an instrument has no possible edge under every other market-behaviour hypothesis.

## 5. Reserve instrument status

The eight Phase 7C reserve instruments are:
`1HZ50V`, `BOOM150N`, `CRASH150N`, `JD10`, `RB200`, `RDBEAR`, `R_75`, and `stpRNG3`.

They were not included in the Phase 7D–7F eight-instrument event studies reviewed here. Phase 7H therefore makes no claim about their signal performance and does not rank them by profitability.

**Disposition:** eligible for a separately scoped exploratory discovery screen using only the first-80% prefix. No reserve instrument is yet a candidate for holdout validation.

## 6. Phase 7H decision

**No strategy candidate is promoted to cost-aware simulation or deployment.**

Reasons:
1. The only Holm-significant discovery anomaly led to a reversal hypothesis that failed its untouched holdout.
2. The other seven primary instruments produced no Holm-significant breakout or reversal result in the tested families.
3. Existing discovery data are short (approximately 6.19 days median in the D.1 inventory), limiting claims about regime diversity and durability.
4. None of these tests establishes net profitability after spread, commission, slippage, latency, execution constraints, or risk sizing.

The 47-instrument continuity result remains a data-quality/coverage finding only. It is not a set of 47 proven profitable instruments.

## 7. Recommended next phase — Phase 7I

Conduct a reserve-only exploratory screen on the eight reserve instruments, with these boundaries:

- Use the same immutable D.1 archive baseline and first-80% prefix only.
- Verify each reserve symbol against the D.1 inventory and SHA-256 before analysis.
- Keep the final 20% suffix completely unread.
- Predeclare the signal definitions, horizons, event spacing, minimum event counts, and complete multiple-testing family before running.
- Treat any findings as exploratory, not independent validation.
- Do not include RB100 or re-open its failed holdout hypothesis.
- If a reserve candidate emerges, freeze exactly one instrument/rule/horizon family in a new protocol before separately authorizing any untouched holdout access.
- Do not run a cost-aware simulation until a candidate has passed a genuinely independent statistical validation and the contract/cost model is documented.

The next phase must not silently expand the number of tests after results are seen. Any added symbol, signal family, threshold, or horizon must be included in the preregistered multiplicity plan.

## 8. Safety and integrity

- Historical research only.
- Trading operations: NONE.
- Broker authentication: false.
- External transmission: disabled.
- No archive or holdout files modified by Phase 7H.
- No deployment authorization granted.

## 9. Final status

**PHASE 7H: COMPLETE — NO PRIMARY CANDIDATE PROMOTED.**

**NEXT: PHASE 7I — RESERVE-ONLY EXPLORATORY DISCOVERY, FIRST-80% PREFIX ONLY.**
