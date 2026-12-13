"""Read and compare ArchUnit's default text violation store."""
from collections import Counter
import re


RULE_INDEX = "stored.rules"


def store_files(directory):
    if directory.is_symlink() or not (directory / RULE_INDEX).is_file():
        raise ValueError("ArchUnit violation store requires stored.rules")
    files = {path.name: path for path in sorted(directory.iterdir())}
    if len(files) < 2 or any(path.is_symlink() or not path.is_file() for path in files.values()):
        raise ValueError("ArchUnit violation store requires a flat directory of regular rule files")
    return files


def resolved_violations(reviewed, evaluated):
    before, after = store_files(reviewed), store_files(evaluated)
    if before.keys() != after.keys() or before[RULE_INDEX].read_bytes() != after[RULE_INDEX].read_bytes():
        raise ValueError("ArchUnit changed the reviewed rule index or file inventory")
    count = 0
    for name in before.keys() - {RULE_INDEX}:
        known, remaining = (_entries(store[name]) for store in (before, after))
        if remaining - known:
            raise ValueError("ArchUnit added entries to the reviewed violation store")
        count += sum((known - remaining).values())
    return count


def _entries(path):
    # ArchUnit escapes embedded line breaks in a single violation with a backslash.
    text = path.read_bytes().replace(b"\r\n", b"\n")
    return Counter(line for line in re.split(rb"(?<!\\)\n", text) if line)
