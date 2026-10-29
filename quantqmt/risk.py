"""Risk checks use explicit operator limits; no strategy may override a latched halt."""

import math


def check_limits(limits):
    required = {"max_position_weight", "max_daily_loss", "max_drawdown", "max_daily_turnover"}
    if not required <= set(limits):
        raise ValueError("Explicit risk limits are required: " + ", ".join(sorted(required)))
    for key in required:
        value = limits[key]
        if not isinstance(value, (float, int)) or not math.isfinite(value) or value <= 0:
            raise ValueError("Invalid risk limit: " + key)
        if key != "max_daily_turnover" and value > 1:
            raise ValueError("Risk fraction exceeds one: " + key)
    return limits


def validate_orders(weights, orders, equity, limits):
    check_limits(limits)
    if any(w > limits["max_position_weight"] for w in weights.values()):
        raise ValueError("Position weight exceeds risk limit")
    turnover = sum(o["quantity"] * o["price"] for o in orders) / equity
    if turnover > limits["max_daily_turnover"]:
        raise ValueError("Daily turnover exceeds risk limit")


def loss_reason(equity, previous_close, peak, limits):
    for key in ("max_daily_loss", "max_drawdown"):
        if key not in limits or not 0 < limits[key] <= 1:
            raise ValueError("Invalid loss limit: " + key)
    if previous_close and equity / previous_close - 1 <= -limits["max_daily_loss"]:
        return "daily_loss"
    if peak and equity / peak - 1 <= -limits["max_drawdown"]:
        return "drawdown"
    return ""
