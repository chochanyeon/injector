"""State file checksums and bounded retries for Windows sharing failures."""
import errno
from hashlib import sha256
import os
import time


def file_digest(path):
    digest = sha256()
    size = 0
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
            size += len(chunk)
    return {"sha256": digest.hexdigest(), "bytes": size}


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
