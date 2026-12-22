"""Studiotrade Agent Terminal: a trading terminal with no human UI."""

from .errors import TerminalError
from .terminal import Terminal

__version__ = "0.1.0"
__all__ = ["Terminal", "TerminalError"]
