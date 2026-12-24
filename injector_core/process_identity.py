"""Track Linux process starts independently of wall-clock changes."""
from functools import lru_cache
from pathlib import Path
import sys

import psutil


@lru_cache(maxsize=1)
def _boot_id():
    return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()


def _linux_start(pid):
    try:
        # The command name can include spaces and parentheses. Field 22 is
        # the start time in ticks relative to boot.
        stat = Path(f"/proc/{pid}/stat").read_bytes()
        ticks = stat.rsplit(b") ", 1)[1].split()[19].decode("ascii")
    except FileNotFoundError as error:
        raise psutil.NoSuchProcess(pid) from error
    except PermissionError as error:
        raise psutil.AccessDenied(pid) from error
    return f"{_boot_id()}:{ticks}"


def record_process(pid, time_field):
    process = psutil.Process(pid)
    record = {"pid": pid, time_field: process.create_time()}
    if sys.platform.startswith("linux"):
        record["linuxStart"] = _linux_start(pid)
    return record


def is_same_process(process, record, time_field):
    if "linuxStart" in record:
        return sys.platform.startswith("linux") and _linux_start(process.pid) == record["linuxStart"]
    return process.create_time() == record[time_field]
