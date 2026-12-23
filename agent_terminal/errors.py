from typing import Any

SOURCE_TROUBLE = {"bad_key", "refused", "source_error", "too_many_requests", "unreachable"}
NOT_THERE = {"no_price", "not_found"}


class TerminalError(Exception):
    """A problem the calling agent can act on."""

    def __init__(self, code: str, message: str, **details: Any) -> None:
        super().__init__(message)
        self.code = code
        self.details = details

    def as_dict(self) -> dict:
        return {"error": self.code, "message": str(self), **self.details}
