# D.A.T.E. — Dataset Qualification Policy

**Document:** Dataset Qualification Policy  
**Project:** Deriv Automated Trading Engine (D.A.T.E.)  
**Policy version:** 1.0  
**Status:** Initial policy  
**Scope:** Historical market-data research  
**Execution status:** Research only — trading disabled

---

## 1. Purpose

This policy establishes the minimum standards that historical market datasets must satisfy before they can be used for structured scalping or intraday strategy research.

The purpose is to prevent insufficient historical depth, missing observations, malformed records, or unresolved data-quality problems from producing misleading research conclusions.

Qualification is assessed separately for each instrument and each research category.

Passing this policy does not establish that a strategy is profitable or suitable for live trading.

## 2. General Qualification Principles

All datasets must follow these principles:

1. Historical data must originate from Deriv's public market-data interface.
2. Dataset integrity must be independently auditable.
3. Missing observations must be measured and disclosed.
4. Missing candles or ticks must never be fabricated or interpolated.
5. Duplicate observations must not be silently accepted.
6. Structural data-quality failures must be investigated before qualification.
7. Research results must retain sufficient information to reproduce the underlying dataset and its evaluation.

## 3. Common Integrity Requirements

Every dataset must pass the following common integrity checks.

| Integrity measure | Requirement |
|---|---|
| Invalid OHLC rows | Zero |
| Duplicate timestamps | Zero |
| Out-of-order timestamps | Zero |
| Irregular candle intervals | Zero |
| Malformed records | Zero |
| Invalid OHLC relationships | Zero |
| Monthly archive placement | Correct |
| Missing intervals | Measured and disclosed |
| Missing-data fabrication | Prohibited |

For candle datasets:

- High must be greater than or equal to open, close, and low.
- Low must be less than or equal to open, close, and high.
- Prices must be finite and valid.
- Timestamps must be strictly chronological.
- Every observed interval must follow the expected candle interval.

A missing interval is not automatically a structural integrity failure. It must be recorded, quantified, and evaluated against the relevant research requirements.

Known interruptions may be documented, but documentation alone does not automatically make a dataset eligible.

A dataset with unresolved structural integrity failures cannot qualify.

## 4. Scalping Dataset Qualification

Scalping research requires sufficiently detailed historical tick data.

One-minute candles alone are not sufficient to qualify a dataset for tick-based scalping research.

### Minimum requirements

| Requirement | Initial threshold |
|---|---:|
| Historical tick-data depth | 30 calendar days |
| Preferred historical depth | 90+ calendar days |
| Data type | Historical tick observations |
| Timestamp integrity | Must pass common integrity requirements |
| Missing periods | Must be identified and disclosed |
| Instrument consistency | Same instrument throughout the evaluated sample |

### Qualification interpretation

- **30 days:** Minimum threshold for exploratory scalping research.
- **90+ days:** Preferred depth for more robust historical investigation.
- **Below 30 days:** Not qualified for the intended historical scalping research standard.

A small collection of recent ticks may be useful for initial technical testing, but it must not be treated as a sufficient historical research dataset.

## 5. Intraday Dataset Qualification

Intraday research will initially use one-minute OHLC candle history.

### Minimum requirements

| Requirement | Initial threshold |
|---|---:|
| Historical depth | 60 calendar days |
| Preferred historical depth | 180+ calendar days |
| Candle interval | One minute |
| Minimum coverage | 98% |
| Complete UTC days | At least 30 |
| Longest unexplained gap | No more than 15 minutes |
| Structural integrity | Must pass common integrity requirements |

### Coverage calculation

Coverage is calculated as:

\[
\text{Coverage} =
\frac{\text{Observed valid candle slots}}
{\text{Expected candle slots}}
\times 100
\]

Expected candle slots must be calculated using the relevant instrument's actual available trading periods where these are known.

If trading schedules or interruptions are uncertain, the audit must disclose the assumption used rather than silently excluding missing periods.

### Gap requirements

- All missing intervals must be measured.
- Known interruptions must be documented where evidence is available.
- Unexplained gaps exceeding 15 minutes prevent intraday qualification.
- No missing candle may be artificially generated to improve coverage.
- A dataset that meets the overall coverage percentage but fails the complete-day or gap requirements is not fully qualified.

## 6. Qualification Statuses

Every instrument must receive an explicit status for each research category.

### QUALIFIED

The dataset satisfies all mandatory requirements for the relevant research category.

It may proceed to the next stage of historical strategy research.

### CONDITIONALLY QUALIFIED

The dataset satisfies some requirements but has a documented limitation that restricts its use.

The limitation must be stated clearly, and research must not treat the dataset as fully qualified.

Conditional status cannot override a failed mandatory integrity requirement.

### NOT QUALIFIED

The dataset fails one or more mandatory requirements, lacks sufficient historical depth, or has unresolved structural integrity problems.

It must not be used as a qualified historical research dataset.

## 7. Qualification Is Instrument-Specific

Qualification must never be assigned to an entire instrument category merely because some instruments pass.

Each instrument must be evaluated independently.

For example:

- One synthetic index may qualify for intraday research.
- Another may remain conditionally qualified because of documented gaps.
- Another may remain unqualified because its historical depth is insufficient.

A qualification decision must identify the instrument, research category, audit date, dataset period, and supporting audit results.

## 8. Dataset Preparation Requirements

Before a dataset enters formal strategy research:

1. Run the archive integrity audit.
2. Run the dataset coverage audit.
3. Confirm the historical period and available observations.
4. Identify missing intervals and complete UTC days.
5. Apply the relevant category-specific thresholds.
6. Assign a qualification status.
7. Preserve the source data unchanged.
8. Record the dataset version and preparation methodology.

Prepared research datasets must be reproducible from the archived source data.

The preparation process must not silently discard inconvenient observations or alter historical prices.

Any filtering or exclusion must be documented.

## 9. Research Limitations

Dataset qualification is a prerequisite for reliable historical investigation, not proof of trading performance.

Even a qualified dataset does not establish:

- A profitable trading strategy.
- A predictive advantage.
- Realistic Deriv Options payouts.
- Execution quality.
- Slippage or latency performance.
- Live-market robustness.

Strategy evaluation must separately account for the relevant contract terms, payouts, transaction economics, execution conditions, and out-of-sample performance.

## 10. Policy Review

These thresholds are initial research standards.

They may be revised when sufficient evidence supports a change.

Any revision must:

- Identify the reason for the change.
- Preserve the previous policy version.
- Document the revised thresholds.
- Explain the effect on existing qualification decisions.
- Avoid weakening integrity requirements merely to qualify an instrument.

## 11. Current Project Boundary

D.A.T.E. remains in its public-data research phase.

At this stage:

- No Deriv account authentication is required.
- No proposal requests are made.
- No contracts are purchased.
- No trades are executed.
- No live trading is enabled.

Dataset qualification does not authorize trading execution.

---

**End of policy — Version 1.0**
