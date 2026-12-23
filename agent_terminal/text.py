"""Small helpers for turning numbers and errors into something readable."""

from .errors import TerminalError


def tidy(value: float) -> float:
    return float(f"{value:.10g}")


def yearly_pct(rate: float, hours: float) -> float:
    """A funding rate as percent a year, simply added up."""
    return round(rate * 24 * 365 / hours * 100, 2)


def say(error: Exception) -> str:
    return str(error) if isinstance(error, TerminalError) else f"It sent something unexpected ({type(error).__name__})."


def span(seconds: float) -> str:
    for size, name in ((86400, "days"), (3600, "hours"), (60, "minutes")):
        if seconds >= size * 1.5:
            return f"{seconds / size:.0f} {name}"
    return f"{seconds:.0f} seconds"
