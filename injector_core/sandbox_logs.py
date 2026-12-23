"""Masked archive and bounded cursor shared by local and Podman log readers."""
from contextlib import closing, ExitStack
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys


_LIMIT = 1000
_LINE_BYTES = 4096
_MAX_LINE_BYTES = 1024 * 1024
_OVERSIZED = "[oversized log line discarded]"
CAPTURE_ISSUES = ("archive-incomplete", "cursor-incomplete", "oversized-lines")
_ESCAPES = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|[\x00-\x08\x0b-\x1f\x7f]")


def _batches(stream):
    """Commit available lines together without waiting for a quiet pipe to fill."""
    pending = bytearray()
    discarding = False
    while chunk := stream.read1(65536):
        batch = []
        parts = chunk.split(b"\n")
        for index, part in enumerate(parts):
            if not discarding:
                if len(pending) + len(part) > _MAX_LINE_BYTES:
                    pending.clear()
                    discarding = True
                    batch.append(None)
                else:
                    pending.extend(part)
            if index < len(parts) - 1:
                if not discarding:
                    batch.append(bytes(pending))
                pending.clear()
                discarding = False
        if batch:
            yield batch
    if pending:
        yield [bytes(pending)]


def capture(stream, path, secrets):
    path = Path(path)
    archive = path.with_suffix(".txt")
    issues = set()

    def issue(code, message):
        if code in issues:
            return
        issues.add(code)
        try:
            os.close(os.open(path.with_suffix("." + code), os.O_CREAT | os.O_WRONLY, 0o600))
        except OSError:
            pass
        try:
            print(message, file=sys.stderr, flush=True)
        except OSError:
            pass

    values = sorted({value for value in secrets if value}, key=lambda value: (-len(value), value))
    mask = re.compile("|".join(map(re.escape, values))) if values else None
    with ExitStack() as files:
        try:
            descriptor = os.open(archive, os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o600)
            full = files.enter_context(os.fdopen(descriptor, "wb", buffering=0))
        except OSError as error:
            issue("archive-incomplete", f"Masked log archive unavailable: {error}")
            full = None
        try:
            os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
            db = files.enter_context(closing(sqlite3.connect(path, timeout=0.5)))
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE IF NOT EXISTS log (seq INTEGER PRIMARY KEY AUTOINCREMENT, time TEXT, text TEXT)")
        except (OSError, sqlite3.Error) as error:
            issue("cursor-incomplete", f"Live log cursor unavailable: {error}")
            db = None
        for batch in _batches(stream):
            if full is None and db is None:
                continue
            rows = []
            archive_lines = []
            for data in batch:
                if data is None:
                    text = _OVERSIZED
                    issue("oversized-lines", "Discarded oversized log output")
                else:
                    text = _ESCAPES.sub("", data.decode("utf-8", errors="replace").rstrip("\r"))
                    if mask is not None:
                        text = mask.sub("<redacted>", text)
                encoded = text.encode("utf-8")
                if len(encoded) > _MAX_LINE_BYTES:
                    text = _OVERSIZED
                    encoded = text.encode("utf-8")
                    issue("oversized-lines", "Discarded oversized masked log output")
                if full is not None:
                    archive_lines.append(encoded + b"\n")
                if data is not None and text != _OVERSIZED and (len(data) > _LINE_BYTES or len(encoded) > _LINE_BYTES):
                    text = "[long log line in archive]" if full is not None else "[long log line unavailable]"
                rows.append((datetime.now(timezone.utc).isoformat(), text))
            if full is not None:
                try:
                    content = b"".join(archive_lines)
                    if full.write(content) != len(content):
                        raise OSError("incomplete archive write")
                except OSError as error:
                    issue("archive-incomplete", f"Masked log archive stopped: {error}")
                    full = None
                    rows = [(when, "[long log line unavailable]" if message == "[long log line in archive]" else message)
                            for when, message in rows]
            if db is not None:
                try:
                    with db:
                        db.executemany("INSERT INTO log(time,text) VALUES (?,?)", rows)
                        db.execute("DELETE FROM log WHERE seq <= (SELECT MAX(seq) FROM log) - ?", (_LIMIT,))
                except sqlite3.Error as error:
                    issue("cursor-incomplete", f"Live log cursor stopped: {error}")
                    db = None


def read(path, after, limit, *, tail=False, contains=None):
    if not path.is_file():
        return [], False, after
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.2)) as db:
        db.execute("BEGIN")
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='log'").fetchone():
            return [], False, after
        first, last = db.execute("SELECT (SELECT MIN(seq) FROM log), (SELECT MAX(seq) FROM log)").fetchone()
        query = "SELECT seq,time,text FROM log WHERE seq > ?"
        if contains:
            needle = contains.casefold()
            db.create_function("matches", 1, lambda line: needle in line.casefold())
            query += " AND matches(text)"
        query += " ORDER BY seq DESC LIMIT ?" if tail else " ORDER BY seq LIMIT ?"
        rows = db.execute(query, (after, limit)).fetchall()
        expired = not tail and first is not None and first > after + 1
        return rows, expired, max(after, last or 0)


def container_logger(path, container, environment, masks):
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    process = subprocess.Popen([sys.executable, "-m", "injector_core.sandbox_logs", str(path), container],
                            cwd=Path(__file__).resolve().parents[1], env=environment, creationflags=flags,
                            stdin=subprocess.PIPE, stdout=sys.stderr, stderr=sys.stderr,
                            start_new_session=os.name != "nt")
    with process.stdin:
        process.stdin.write(json.dumps(masks).encode("utf-8"))
    return process


if __name__ == "__main__":
    path, container = sys.argv[1:]
    masks = json.loads(sys.stdin.buffer.read())
    with subprocess.Popen(["podman", "logs", "--follow", "--timestamps", container],
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0) as process:
        capture(process.stdout, path, masks)
