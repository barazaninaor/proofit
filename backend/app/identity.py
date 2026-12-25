"""The course "identity card": how wild is the stock, what type is it, how big can a position be."""
from __future__ import annotations

import re
from datetime import date
from typing import Any


def identity(facts: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    criteria, rules = config["criteria"], config["identity"]
    cap, shares = facts.get("market_cap"), facts.get("float_shares")
    price, volume = facts.get("price"), facts.get("average_volume")
    age = None
    if facts.get("first_trade_date") and facts.get("as_of"):
        age = (date.fromisoformat(facts["as_of"]) - date.fromisoformat(facts["first_trade_date"])).days

    def test(value: float | None, check: Any) -> bool | None:
        return None if value is None else bool(check(value))

    checks: list[tuple[str, bool | None]] = [
        ("Small company (below $2B)", test(cap, lambda v: v < criteria["market_cap"]["medium_min"])),
        ("Price below $10", test(price, lambda v: v < criteria["price_below_usd"])),
        ("Float below 50M shares", test(shares, lambda v: v < criteria["float_shares_watch"])),
        ("Average volume below 250K", test(volume, lambda v: v < criteria["average_volume_3m_min"])),
        ("52-week range above 2×", test(facts.get("year_range_ratio"), lambda v: v > criteria["year_range_ratio_watch"])),
        ("Moves a lot every day", test(facts.get("volatility_month"), lambda v: v >= rules["high_volatility_percent"])),
        ("Short interest above 10%", test(facts.get("short_percent_float"), lambda v: v > criteria["short_percent_float_watch"])),
        ("Risky industry (biotech or pharma)", None if not facts.get("industry") else facts["industry"] in rules["risky_industries"]),
        ("Listed for less than a year", test(age, lambda v: v <= rules["ipo_days"])),
        ("Recent reverse split", facts.get("recent_reverse_split")),
        ("Many gaps in a year", test(facts.get("gap_count"), lambda v: v >= rules["many_gaps_per_year"])),
    ]
    met = [label for label, value in checks if value]
    known = sum(value is not None for _label, value in checks)
    level = (
        "Extreme" if len(met) >= rules["extreme_factors_min"]
        else "Speculative" if len(met) >= rules["speculative_factors_min"]
        else "Lively" if met else "Calm"
    )
    return {
        "level": level, "factors": met, "score": len(met), "known": known, "total": len(checks),
        "speculative": len(met) >= rules["speculative_factors_min"],
        "is_new_listing": age is not None and age <= rules["ipo_days"], "listing_age_days": age,
    }


LEVERAGED_NAME = re.compile(r"\b[1-4](\.\d+)?x\b|\bultrapro\b|\bleveraged\b|\binverse\b", re.IGNORECASE)


def is_leveraged_fund(stock: dict[str, Any]) -> bool:
    """Funds that multiply or reverse the daily change of an index or a stock."""
    if stock.get("quote_type") != "ETF":
        return False
    category = str(stock.get("fund_category") or "")
    return category.startswith("Trading--") or "Leveraged" in category or bool(LEVERAGED_NAME.search(str(stock.get("name") or "")))


def classify(facts: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    rules = config["classification"]
    growth, beta, pe = facts.get("revenue_growth_percent"), facts.get("beta"), facts.get("trailing_pe")
    eps, dividend = facts.get("trailing_eps"), facts.get("dividend_yield")
    technology = facts.get("sector") in ("Technology", "Communication Services")

    def compare(value: Any, growth_side: bool, value_side: bool) -> str | None:
        return None if value is None else "growth" if growth_side else "value" if value_side else None

    votes = {
        "Revenue growth": compare(growth, (growth or 0) >= rules["growth_revenue_percent"], 0 <= (growth or 0) < 10),
        "Dividend": compare(dividend, dividend == 0, (dividend or 0) > 0),
        "Beta": compare(beta, (beta or 0) > 1.2, (beta or 0) <= 1.1),
        "Profit": compare(eps, (eps or 0) <= 0 or (pe or 0) >= rules["high_pe"], 0 < (pe or 0) <= rules["value_pe_max"]),
        "S&P 500": "value" if facts.get("in_sp500") else None,
        "Sector": "growth" if technology else None,
    }
    growth_votes = [name for name, vote in votes.items() if vote == "growth"]
    value_votes = [name for name, vote in votes.items() if vote == "value"]
    if len(growth_votes) + len(value_votes) < 2:
        return {"type": None, "reasons": []}
    if len(growth_votes) > len(value_votes) and votes["Revenue growth"] != "value":
        return {"type": "Growth", "reasons": growth_votes[:3]}
    if eps is not None and eps <= 0:
        return {"type": "Unclear", "reasons": ["Losing money without fast growth"]}
    kind = (
        "Technology value" if technology and (growth or 0) >= 10
        else "Defensive value" if beta is not None and beta < rules["defensive_beta_max"]
        else "Traditional value"
    )
    return {"type": kind, "reasons": value_votes[:3]}


def position_limit(
    facts: dict[str, Any], profile: dict[str, Any], kind: dict[str, Any], config: dict[str, Any]
) -> dict[str, Any]:
    """Course ceiling for one position. It is a maximum, not a suggestion to buy."""
    rules = config["position_limits"]
    minimums = {key: rules[key] for key in ("minimum_risk_reward", "minimum_target_percent")}
    if str(facts.get("symbol")) in config["portfolio_risk"]["index_etfs"]:
        return {"percent": 100, "steps": ["Main index funds may be up to 100%"], **minimums}
    limit = rules["single_position_percent"]
    steps = [f"Start at {limit}% for one stock"]
    cap = facts.get("market_cap")
    if cap is None or cap < config["criteria"]["market_cap"]["mega_min"]:
        limit -= rules["below_mega_cap_reduction"]
        steps.append(f"−{rules['below_mega_cap_reduction']}% because {'the company size is unknown' if cap is None else 'it is smaller than Mega Cap'}")
    if kind["type"] == "Growth" or profile["is_new_listing"]:
        limit -= rules["growth_or_ipo_reduction"]
        steps.append(f"−{rules['growth_or_ipo_reduction']}% because it is a {'new listing' if profile['is_new_listing'] else 'growth stock'}")
    if profile["level"] == "Extreme" or facts.get("industry") in config["identity"]["risky_industries"]:
        limit = min(limit, rules["extreme_percent"])
        steps.append(f"Limited to {rules['extreme_percent']}% as an extreme speculative stock")
    return {"percent": limit, "steps": steps, **minimums}
