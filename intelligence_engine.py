
import csv
import json
import math
import os
from datetime import datetime, timezone

SOURCE = "reports/market_discovery_latest.json"


def average(values):
    return sum(values) / len(values) if values else None


def standard_deviation(values):
    if len(values) < 2:
        return None

    avg = average(values)

    variance = sum(
        (value - avg) ** 2 for value in values
    ) / (len(values) - 1)

    return math.sqrt(variance)


def calculate_ema(values, period):
    if len(values) < period:
        return None

    result = average(values[:period])
    multiplier = 2 / (period + 1)

    for value in values[period:]:
        result = (
            value * multiplier
            + result * (1 - multiplier)
        )

    return result


def calculate_rsi(values, period=14):
    if len(values) <= period:
        return None

    changes = [
        values[i] - values[i - 1]
        for i in range(1, len(values))
    ]

    recent = changes[-period:]

    gains = [
        max(change, 0)
        for change in recent
    ]

    losses = [
        max(-change, 0)
        for change in recent
    ]

    avg_gain = average(gains)
    avg_loss = average(losses)

    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0

    relative_strength = avg_gain / avg_loss

    return 100 - (100 / (1 + relative_strength))


def analyze_instrument(record):

    prices = []

    for item in record.get("history_prices", []):
        try:
            price = float(item)

            if math.isfinite(price):
                prices.append(price)

        except (TypeError, ValueError):
            continue

    result = {
        "symbol": record.get("symbol"),
        "display_name": record.get("display_name"),
        "source_status": record.get("status"),
        "ticks_available": len(prices),
        "latest_price": prices[-1] if prices else None,
        "ema_9": None,
        "ema_21": None,
        "rsi_14": None,
        "momentum_10": None,
        "return_volatility": None,
        "trend": "INSUFFICIENT_DATA",
        "market_condition": "INSUFFICIENT_DATA",
        "scalping_review": "NO",
        "intraday_status": "NOT_EVALUATED",
        "research_score": 0,
        "note": ""
    }

    if len(prices) < 30:
        result["note"] = (
            "Insufficient historical prices. "
            "At least 30 valid ticks are required."
        )
        return result

    ema9 = calculate_ema(prices, 9)
    ema21 = calculate_ema(prices, 21)
    rsi14 = calculate_rsi(prices, 14)

    momentum = prices[-1] - prices[-11]

    returns = []

    for previous, current in zip(
        prices[:-1], prices[1:]
    ):
        if previous != 0:
            returns.append(
                (current - previous) / previous
            )

    volatility = standard_deviation(returns[-30:])

    result.update({
        "ema_9": ema9,
        "ema_21": ema21,
        "rsi_14": rsi14,
        "momentum_10": momentum,
        "return_volatility": volatility
    })

    difference = ema9 - ema21

    if difference > 0:
        trend = "UP"
    elif difference < 0:
        trend = "DOWN"
    else:
        trend = "FLAT"

    result["trend"] = trend

    relative_gap = (
        abs(difference) / abs(prices[-1])
        if prices[-1] != 0
        else 0
    )

    if relative_gap < 0.00005:
        condition = "POSSIBLE_RANGE"
    else:
        condition = "DIRECTIONAL_MOVEMENT"

    result["market_condition"] = condition

    # Preliminary research score only.
    score = 0

    if trend in ("UP", "DOWN"):
        score += 30

    if rsi14 is not None and (
        rsi14 >= 55 or rsi14 <= 45
    ):
        score += 25

    if (
        trend == "UP" and momentum > 0
    ) or (
        trend == "DOWN" and momentum < 0
    ):
        score += 25

    if condition == "DIRECTIONAL_MOVEMENT":
        score += 20

    result["research_score"] = score

    if score >= 70 and condition == "DIRECTIONAL_MOVEMENT":
        result["scalping_review"] = "REVIEW"

    result["note"] = (
        "Preliminary tick-based analysis. REVIEW is a research flag, "
        "not a trade instruction. No profitability has been established."
    )

    return result


def main():

    print("======================================", flush=True)
    print("D.A.T.E. INTELLIGENCE ENGINE", flush=True)
    print("PHASE 2 - MARKET ANALYSIS", flush=True)
    print("======================================", flush=True)

    if not os.path.exists(SOURCE):
        raise FileNotFoundError(
            f"{SOURCE} not found. Run market_scanner.py first."
        )

    with open(SOURCE, "r", encoding="utf-8") as file:
        source = json.load(file)

    instruments = source.get("symbols", [])

    analyses = [
        analyze_instrument(item)
        for item in instruments
    ]

    summary = {
        "instruments_received": len(analyses),
        "instruments_with_30_plus_ticks": sum(
            item["ticks_available"] >= 30
            for item in analyses
        ),
        "scalping_review_candidates": sum(
            item["scalping_review"] == "REVIEW"
            for item in analyses
        ),
        "intraday_candidates": 0,
        "trading_enabled": False
    }

    output = {
        "engine": "D.A.T.E. Intelligence Engine",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "summary": summary,
        "instruments": analyses
    }

    os.makedirs("reports", exist_ok=True)

    with open(
        "reports/intelligence_latest.json",
        "w",
        encoding="utf-8"
    ) as file:
        json.dump(output, file, indent=2)

    if analyses:
        fields = list(analyses[0].keys())
    else:
        fields = ["symbol", "ticks_available"]

    with open(
        "reports/intelligence_latest.csv",
        "w",
        newline="",
        encoding="utf-8"
    ) as file:

        writer = csv.DictWriter(
            file,
            fieldnames=fields
        )

        writer.writeheader()
        writer.writerows(analyses)

    print(f"INTELLIGENCE SUMMARY: {summary}", flush=True)
    print("Intelligence reports generated.", flush=True)


if __name__ == "__main__":
    main()
