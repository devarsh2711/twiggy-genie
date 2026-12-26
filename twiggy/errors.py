"""One error type for every rule the backend enforces.

REST turns it into an HTTP status, MCP into an `isError` result. Both carry the same
machine-readable `code`, so an agent can react to the reason and not to the wording.
"""

from typing import Any


class TwiggyError(Exception):
    def __init__(self, code: str, message: str, status: int = 409, **details: Any):
        super().__init__(message)
        self.code, self.message, self.status, self.details = code, message, status, details

    def as_dict(self) -> dict[str, Any]:
        return {"error": {"code": self.code, "message": self.message, **self.details}}
