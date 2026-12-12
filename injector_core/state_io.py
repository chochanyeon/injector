"""Bounded retries for sharing failures on Windows state files."""
import errno
import os
import time


def state_io(operation):
    # A reader or filesystem scanner can briefly deny replacement on Windows.
    deadline = time.monotonic() + 2
    while True:
        try:
            return operation()
        except PermissionError as error:
            sharing_error = os.name == "nt" and (getattr(error, "winerror", None) in (5, 32) or error.errno == errno.EACCES)
            if not sharing_error or time.monotonic() >= deadline:
                raise
            time.sleep(0.02)
