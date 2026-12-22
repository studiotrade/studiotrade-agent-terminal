"""Volatility and Greeks from an option's price, for venues that leave them out.

This is Black's 1976 formula, with no interest.
"""

from math import erfc, exp, log, pi, sqrt

from .model import Side

YEAR = 365 * 86400
LOWEST_IV, HIGHEST_IV = 0.001, 20.0


def price(side: Side, forward: float, strike: float, seconds: float, iv: float) -> float:
    spread = iv * sqrt(seconds / YEAR)
    up = log(forward / strike) / spread + spread / 2
    call = forward * _below(up) - strike * _below(up - spread)
    return call if side == Side.CALL else call - forward + strike


def greeks(side: Side, forward: float, strike: float, seconds: float, iv: float) -> dict[str, float]:
    """Vega is per point of volatility. Theta is per day, or for the time left on the last day, as exchanges show it."""
    spread = iv * sqrt(seconds / YEAR)
    up = log(forward / strike) / spread + spread / 2
    height = exp(-up * up / 2) / sqrt(2 * pi)
    found = {"delta": _below(up) - (side == Side.PUT), "gamma": height / (forward * spread),
             "vega_per_iv_point": forward * height * sqrt(seconds / YEAR) / 100,
             "theta_per_day": -forward * height * iv / (2 * sqrt(seconds / YEAR)) / 365 * min(seconds / 86400, 1)}
    return {name: float(f"{value:.6g}") for name, value in found.items()}


def volatility(side: Side, forward: float, strike: float, seconds: float, paid: float) -> float | None:
    """The volatility that gives this price, or None when no volatility does."""
    low, high = LOWEST_IV, HIGHEST_IV
    if not price(side, forward, strike, seconds, low) < paid < price(side, forward, strike, seconds, high):
        return None
    for _ in range(50):
        middle = (low + high) / 2
        low, high = (middle, high) if price(side, forward, strike, seconds, middle) < paid else (low, middle)
    return round(low, 4)


def _below(x: float) -> float:
    """The share of a normal curve below x."""
    return erfc(-x / sqrt(2)) / 2
