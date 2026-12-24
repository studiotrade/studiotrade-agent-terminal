import traceback
from pathlib import Path
from typing import Any

NEVER_ASKED = {"needs_key", "not_available"}
ANSWERED = {"no_price", "one_sided"}
NOT_THERE = {"no_price", "not_found"}


class TerminalError(Exception):
    """A problem the calling agent can act on."""

    def __init__(self, code: str, message: str, **details: Any) -> None:
        super().__init__(message)
        self.code = code
        self.details = details

    def as_dict(self) -> dict:
        return {"error": self.code, "message": str(self), **self.details}


def what_broke(error: Exception, file: Path | None = None) -> str:
    """What kind of error it was, and the last line of ours, or of `file`, that it came through.

    Never its own words, because they could quote a key from the settings, and other programs can read this.
    """
    ours = str(file or Path(__file__).parent)
    steps = [step for step in traceback.extract_tb(error.__traceback__) if step.filename.startswith(ours)]
    line = error.lineno if file and isinstance(error, SyntaxError) else steps[-1].lineno if steps else None
    where = "" if file or not steps else f" in {Path(steps[-1].filename).name}"
    return type(error).__name__ + where + (f" on line {line}" if line else "")
