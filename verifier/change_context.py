"""Fingerprint verification inputs without putting environment values in reports."""
import hmac
import json
import os
import secrets
import sys


def create_key(run):
    fd = os.open(run / ".execution-key", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(secrets.token_bytes(32))


def fingerprint(run, checks):
    key = (run / ".execution-key").read_bytes()
    if len(key) != 32:
        raise ValueError("Execution input fingerprint key is unavailable")
    environment = os.environ.copy()
    # Shell bookkeeping may differ between two invocations in the same context.
    inherited = sorted((name, value) for name, value in environment.items()
                       if name not in {"PWD", "OLDPWD", "SHLVL", "_"})
    result = {}
    for check in checks:
        names = check.get("environmentInputs")
        inputs = inherited
        if names is not None:
            names = [name.upper() if os.name == "nt" else name for name in names]
            missing = sorted(set(names) - environment.keys())
            if missing:
                raise ValueError(f"{check['id']}: missing execution inputs {', '.join(missing)}")
            inputs = [(name, environment[name]) for name in sorted(names)]
        body = json.dumps([sys.platform, sys.executable, sys.version, inputs], ensure_ascii=True).encode()
        result[check["id"]] = hmac.digest(key, body, "sha256").hex()
    return result
