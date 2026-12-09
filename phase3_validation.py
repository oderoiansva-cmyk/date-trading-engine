
import csv
import json
import math
import os
from datetime import datetime, timezone

SOURCE = "reports/market_discovery_latest.json"
OUTPUT_JSON = "reports/phase3_validation_latest.json"
OUTPUT_CSV = "reports/phase3_validation_latest.csv"

HORIZONS = [5, 10, 20, 50]
TRAIN_RATIO = 0.70

EMA_FAST = 9
EMA_SLOW = 21
RSI_PERIOD = 14
MOMENTUM_PERIOD = 10


def validate_record(record):
    raw_prices = record.get("history_prices", [])
    raw_times = record.get("history_times", [])

    if len(raw_prices) != len(raw_times):
        raise ValueError("Price and timestamp arrays are misaligned.")

    prices = []
    times = []

    for value in raw_prices:
        number = float(value)

        if not math.isfinite(number) or number <= 0:
            raise ValueError("Invalid or non-positive price detected.")

        prices.append(number)

    for value in raw_times:
        timestamp = int(value)

        if timestamp <= 0:
            raise ValueError("Invalid timestamp detected.")

        times.append(timestamp)

    for i in range(1, len(times)):
        if times[i] <= times[i - 1]:
            raise ValueError(
                "Timestamps must be strictly increasing."
            )

    return prices, times


def calculate_ema_series(prices, period):
    result = [None] * len(prices)

    if len(prices) < period:
        return result

    current = sum(prices[:period]) / period
    result[period - 1] = current

    multiplier = 2 / (period + 1)

    for i in range(period, len(prices)):
        current = (
            prices[i] * multiplier
            + current * (1 - multiplier)
        )
        result[i] = current

    return result


def calculate_rsi_series(prices, period=14):
    result = [None] * len(prices)

    if len(prices) <= period:
        return result

    changes = [
        prices[i] - prices[i - 1]
        for i in range(1, len(prices))
    ]

    gains = [max(change, 0) for change in changes]
    losses = [max(-change, 0) for change in changes]

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    def calculate_value(gain, loss):
        if loss == 0:
            return 100.0 if gain > 0 else 50.0

        relative_strength = gain / loss
        return 100 - (100 / (1 + relative_strength))

    result[period] = calculate_value(avg_gain, avg_loss)

    for i in range(period + 1, len(prices)):
        change_index = i - 1

        avg_gain = (
            avg_gain * (period - 1)
            + gains[change_index]
        ) / period

        avg_loss = (
            avg_loss * (period - 1)
            + losses[change_index]
        ) / period

        result[i] = calculate_value(avg_gain, avg_loss)

    return result


def build_indicators(prices):
    ema_fast = calculate_ema_series(prices, EMA_FAST)
    ema_slow = calculate_ema_series(prices, EMA_SLOW)
    rsi = calculate_rsi_series(prices, RSI_PERIOD)

    momentum = [None] * len(prices)

    for i in range(MOMENTUM_PERIOD, len(prices)):
        momentum[i] = prices[i] - prices[i - MOMENTUM_PERIOD]

    return ema_fast, ema_slow, rsi, momentum


def build_signals(prices):
    ema_fast, ema_slow, rsi, momentum = build_indicators(prices)

    signals = {
        "EMA_CROSSOVER": [],
        "EMA_MOMENTUM": [],
        "EMA_MOMENTUM_RSI": []
    }

    previous_fast = None
    previous_slow = None

    previous_momentum_state = False
    previous_confirmed_state = False

    for i in range(len(prices)):
        fast = ema_fast[i]
        slow = ema_slow[i]
        rsi_value = rsi[i]
        momentum_value = momentum[i]

        if fast is None or slow is None or momentum_value is None:
            continue

        # Hypothesis 1: EMA crossover.
        if previous_fast is not None and previous_slow is not None:
            previous_difference = previous_fast - previous_slow
            current_difference = fast - slow

            if previous_difference <= 0 and current_difference > 0:
                signals["EMA_CROSSOVER"].append({
                    "index": i,
                    "direction": 1
                })

            elif previous_difference >= 0 and current_difference < 0:
                signals["EMA_CROSSOVER"].append({
                    "index": i,
                    "direction": -1
                })

        # Hypothesis 2: EMA alignment plus momentum.
        bullish = fast > slow and momentum_value > 0
        bearish = fast < slow and momentum_value < 0

        momentum_state = bullish or bearish

        if momentum_state and not previous_momentum_state:
            signals["EMA_MOMENTUM"].append({
                "index": i,
                "direction": 1 if bullish else -1
            })

        previous_momentum_state = momentum_state

        # Hypothesis 3: EMA, momentum and RSI confirmation.
        confirmed_bullish = (
            bullish
            and rsi_value is not None
            and rsi_value >= 55
        )

        confirmed_bearish = (
            bearish
            and rsi_value is not None
            and rsi_value <= 45
        )

        confirmed_state = confirmed_bullish or confirmed_bearish

        if confirmed_state and not previous_confirmed_state:
            signals["EMA_MOMENTUM_RSI"].append({
                "index": i,
                "direction": 1 if confirmed_bullish else -1
            })

        previous_confirmed_state = confirmed_state

        previous_fast = fast
        previous_slow = slow

    return signals


def determine_training_baseline(prices, horizon, split):
    positive = 0
    negative = 0

    # Non-overlapping training movements.
    index = 0

    while index + horizon < split:
        movement = prices[index + horizon] - prices[index]

        if movement > 0:
            positive += 1
        elif movement < 0:
            negative += 1

        index += horizon

    if positive == 0 and negative == 0:
        return None, 0

    direction = 1 if positive >= negative else -1

    return direction, positive + negative


def evaluate_signal(prices, signal, horizon):
    index = signal["index"]
    direction = signal["direction"]

    entry = prices[index]
    future = prices[index + horizon]

    signed_move = (future - entry) * direction

    signed_return_pct = (
        signed_move / abs(entry)
    ) * 100

    future_prices = prices[index + 1:index + horizon + 1]

    if direction == 1:
        favourable = max(future_prices) - entry
        adverse = min(future_prices) - entry
    else:
        favourable = entry - min(future_prices)
        adverse = entry - max(future_prices)

    return {
        "correct": signed_move > 0,
        "no_move": signed_move == 0,
        "signed_return_pct": signed_return_pct,
        "favourable_pct": (
            favourable / abs(entry)
        ) * 100,
        "adverse_pct": (
            adverse / abs(entry)
        ) * 100
    }


def evaluate_period(
    prices,
    signals,
    horizon,
    start,
    end,
    baseline_direction=None
):
    observations = []
    baseline_correct = 0
    baseline_directional_count = 0

    skipped_overlap = 0
    next_available_index = start

    for signal in signals:
        index = signal["index"]

        if index < start:
            continue

        if index + horizon >= end:
            continue

        # Prevent overlapping forward evaluation windows.
        if index < next_available_index:
            skipped_overlap += 1
            continue

        observation = evaluate_signal(prices, signal, horizon)
        observations.append(observation)

        if baseline_direction is not None:
            movement = prices[index + horizon] - prices[index]

            if movement != 0:
                baseline_directional_count += 1

                if movement * baseline_direction > 0:
                    baseline_correct += 1

        next_available_index = index + horizon + 1

    count = len(observations)

    directional = [
        item for item in observations
        if not item["no_move"]
    ]

    directional_count = len(directional)
    correct_count = sum(item["correct"] for item in directional)

    incorrect_count = directional_count - correct_count
    no_move_count = count - directional_count

    if count == 0:
        return {
            "signal_count": 0,
            "directional_count": 0,
            "correct_count": 0,
            "incorrect_count": 0,
            "no_move_count": 0,
            "directional_accuracy_pct": None,
            "no_move_pct": None,
            "average_signed_return_pct": None,
            "average_favourable_pct": None,
            "average_adverse_pct": None,
            "baseline_direction": None,
            "baseline_sample_count": 0,
            "baseline_accuracy_pct": None,
            "overlapping_signals_skipped": skipped_overlap
        }

    baseline_accuracy = None

    if baseline_direction is not None and baseline_directional_count:
        baseline_accuracy = (
            baseline_correct / baseline_directional_count
        ) * 100

    return {
        "signal_count": count,
        "directional_count": directional_count,
        "correct_count": correct_count,
        "incorrect_count": incorrect_count,
        "no_move_count": no_move_count,
        "directional_accuracy_pct": (
            correct_count / directional_count * 100
            if directional_count else None
        ),
        "no_move_pct": no_move_count / count * 100,
        "average_signed_return_pct": (
            sum(x["signed_return_pct"] for x in observations)
            / count
        ),
        "average_favourable_pct": (
            sum(x["favourable_pct"] for x in observations)
            / count
        ),
        "average_adverse_pct": (
            sum(x["adverse_pct"] for x in observations)
            / count
        ),
        "baseline_direction": (
            "LONG" if baseline_direction == 1
            else "SHORT" if baseline_direction == -1
            else None
        ),
        "baseline_sample_count": baseline_directional_count,
        "baseline_accuracy_pct": baseline_accuracy,
        "overlapping_signals_skipped": skipped_overlap
    }


def analyze_instrument(record):
    prices, times = validate_record(record)
    count = len(prices)

    if count < 100:
        return [], "Insufficient history."

    split = int(count * TRAIN_RATIO)

    if split <= max(HORIZONS) or count - split <= max(HORIZONS):
        return [], "Insufficient train/test separation."

    signals_by_rule = build_signals(prices)

    rows = []

    for hypothesis, signals in signals_by_rule.items():
        for horizon in HORIZONS:

            baseline_direction, baseline_training_samples = (
                determine_training_baseline(
                    prices,
                    horizon,
                    split
                )
            )

            train = evaluate_period(
                prices,
                signals,
                horizon,
                0,
                split
            )

            test = evaluate_period(
                prices,
                signals,
                horizon,
                split,
                count,
                baseline_direction
            )

            for period_name, metrics in (
                ("TRAIN", train),
                ("TEST", test)
            ):
                row = {
                    "symbol": record.get("symbol"),
                    "display_name": record.get("display_name"),
                    "ticks_available": count,
                    "first_timestamp": times[0],
                    "last_timestamp": times[-1],
                    "train_boundary_index": split,
                    "hypothesis": hypothesis,
                    "horizon_ticks": horizon,
                    "period": period_name,
                    "baseline_training_samples": (
                        baseline_training_samples
                    ),
                    **metrics
                }

                rows.append(row)

    return rows, None


def main():
    print("======================================", flush=True)
    print("D.A.T.E. PHASE 3B VALIDATION ENGINE", flush=True)
    print("NON-OVERLAPPING HISTORICAL RESEARCH", flush=True)
    print("======================================", flush=True)

    if not os.path.exists(SOURCE):
        raise FileNotFoundError(
            f"Required source not found: {SOURCE}"
        )

    with open(SOURCE, "r", encoding="utf-8") as file:
        source = json.load(file)

    instruments = source.get("symbols", [])

    all_rows = []
    rejected = []

    for index, record in enumerate(instruments, start=1):
        symbol = record.get("symbol", "UNKNOWN")

        try:
            rows, reason = analyze_instrument(record)

            if reason:
                rejected.append({
                    "symbol": symbol,
                    "reason": reason
                })
            else:
                all_rows.extend(rows)

            print(
                f"[{index}/{len(instruments)}] "
                f"{symbol}: {len(rows)} evaluation rows",
                flush=True
            )

        except Exception as error:
            rejected.append({
                "symbol": symbol,
                "reason": str(error)
            })

            print(
                f"[{index}/{len(instruments)}] "
                f"{symbol}: REJECTED - {error}",
                flush=True
            )

    os.makedirs("reports", exist_ok=True)

    summary = {
        "instruments_received": len(instruments),
        "instruments_evaluated": len({
            row["symbol"] for row in all_rows
        }),
        "instruments_rejected": len(rejected),
        "evaluation_rows": len(all_rows),
        "horizons_ticks": HORIZONS,
        "train_ratio": TRAIN_RATIO,
        "hypotheses": [
            "EMA_CROSSOVER",
            "EMA_MOMENTUM",
            "EMA_MOMENTUM_RSI"
        ],
        "non_overlapping_forward_windows": True,
        "baseline_method": (
            "Training-period majority direction, "
            "evaluated on the same test signal timestamps."
        ),
        "trading_enabled": False,
        "note": (
            "Historical directional research only. "
            "Non-overlapping forward windows reduce "
            "overlapping-observation dependence. "
            "This does not eliminate all statistical dependence. "
            "Results exclude contract payouts, fees, "
            "execution delays and slippage. "
            "Not proof of profitability."
        )
    }

    output = {
        "engine": "D.A.T.E. Phase 3B Validation Engine",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "summary": summary,
        "rejected_instruments": rejected,
        "results": all_rows
    }

    with open(OUTPUT_JSON, "w", encoding="utf-8") as file:
        json.dump(output, file, indent=2)

    fields = list(all_rows[0].keys()) if all_rows else [
        "symbol",
        "hypothesis",
        "horizon_ticks",
        "period"
    ]

    with open(
        OUTPUT_CSV,
        "w",
        newline="",
        encoding="utf-8"
    ) as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(all_rows)

    print("======================================", flush=True)
    print(f"PHASE 3B SUMMARY: {summary}", flush=True)
    print(f"REJECTED INSTRUMENTS: {rejected}", flush=True)
    print("Validation research completed.", flush=True)


if __name__ == "__main__":
    main()
