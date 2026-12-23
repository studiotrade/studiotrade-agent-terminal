from typing import Any

NEVER_ASKED = {"needs_key", "not_available", "not_supported"}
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
