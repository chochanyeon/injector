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
_ESCAPES = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|[\x00-\x08\x0b-\x1f\x7f]")


def _batches(stream):
    """Commit available lines together without waiting for a quiet pipe to fill."""
    pending = bytearray()
    while chunk := stream.read1(65536):
        pending.extend(chunk)
        end = pending.rfind(b"\n", -len(chunk)) + 1
        if end:
            yield pending[:end].split(b"\n")[:-1]
            del pending[:end]
    if pending:
        yield [pending]


def capture(stream, path, secrets):
    path = Path(path)
    archive = path.with_suffix(".txt")
    descriptor = os.open(archive, os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as full, ExitStack() as files:
        try:
            os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
            db = files.enter_context(closing(sqlite3.connect(path)))
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE IF NOT EXISTS log (seq INTEGER PRIMARY KEY AUTOINCREMENT, time TEXT, text TEXT)")
        except (OSError, sqlite3.Error) as error:
            print(f"Live log cursor unavailable: {error}", file=sys.stderr, flush=True)
            db = None
        for batch in _batches(stream):
            rows = []
            for data in batch:
                text = _ESCAPES.sub("", data.decode("utf-8", errors="replace").rstrip("\r"))
                for value in secrets:
                    text = text.replace(value, "<redacted>")
                full.write(text + "\n")
                if len(data) > _LINE_BYTES or len(text.encode("utf-8")) > _LINE_BYTES:
                    text = "[long log line in archive]"
                rows.append((datetime.now(timezone.utc).isoformat(), text))
            full.flush()
            if db is not None:
                try:
                    with db:
                        db.executemany("INSERT INTO log(time,text) VALUES (?,?)", rows)
                        db.execute("DELETE FROM log WHERE seq <= (SELECT MAX(seq) FROM log) - ?", (_LIMIT,))
                except sqlite3.Error as error:
                    print(f"Live log cursor stopped: {error}", file=sys.stderr, flush=True)
                    db = None


def read(path, after, limit, *, tail=False, contains=None):
    if not path.is_file():
        return [], False, after
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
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
