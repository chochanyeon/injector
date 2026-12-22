"""Shared verification error types and the run time budget."""
from contextvars import ContextVar
import time


RUN_DEADLINE = ContextVar("verification deadline", default=None)


class VerificationError(ValueError):
    pass


class PreflightError(VerificationError):
    def __init__(self, code, message, **location):
        super().__init__(message)
        self.issue = {"code": code, "message": message, **location}


class RunBudgetExceeded(Exception):
    pass


def _remaining_budget():
    deadline = RUN_DEADLINE.get()
    if deadline is None:
        return float("inf")
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise RunBudgetExceeded
    return remaining
