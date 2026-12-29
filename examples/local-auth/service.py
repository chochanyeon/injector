"""Loopback-only login rehearsal with synthetic identities and short-lived Redis markers."""
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import socket
import sys
from urllib.parse import urlsplit
from uuid import uuid4


ROLE = sys.argv[1]
ENV = os.environ
PUBLIC = {"/hello", "/hello_ops"}
ROUTES = {**dict.fromkeys(PUBLIC, "public"), "/protected": "session", "/login": "login", "/oidc/authorize": "local-oidc"}
MARKETS = {"KR": "domestic", "TW": "international"}


def local_endpoint(name):
    address = urlsplit(ENV[name])
    if (address.scheme != "http" or address.hostname != "127.0.0.1" or not address.port
            or address.username or address.password or address.path not in ("", "/") or address.query or address.fragment):
        raise ValueError(f"{name} requires a loopback HTTP origin")
    return address


def upstream(name, path, market=None):
    address = local_endpoint(name)
    client = http.client.HTTPConnection(address.hostname, address.port, timeout=3)
    try:
        if market:
            client.request("POST", path, headers={"x-market": market})
        else:
            client.request("GET", path)
        response = client.getresponse()
        if response.status != 200:
            raise ValueError("local dependency unavailable")
        return json.loads(response.read(4096))
    finally:
        client.close()


def session_store(command):
    # Only internal constants and generated hexadecimal IDs enter these inline Redis commands.
    with socket.create_connection((ENV["REDIS_HOST"], int(ENV["REDIS_PORT"])), timeout=3) as connection:
        connection.sendall((command + "\r\n").encode("ascii"))
        with connection.makefile("rb") as result:
            reply = result.readline(128).strip()
            if reply.startswith(b"$"):
                size = int(reply[1:])
                if size == -1:
                    return None
                if not 0 <= size <= 64:
                    raise ValueError("unexpected demo role length")
                return result.read(size)
            return reply


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, payload, location=None):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        if location:
            self.send_header("Location", location)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            return self.reply(200, {"ready": True})
        if ROLE == "platform":
            if self.path == "/assets/bootstrap":
                return self.reply(200, {"region": ENV["REGION"]})
        elif self.path == "/routes":
            return self.reply(200, {"routeCount": len(ROUTES), "protectedFilter": ROUTES.get("/protected"),
                                    "loginFilter": ROUTES.get("/login"), "region": region})
        elif self.path in PUBLIC:
            return self.reply(200, {"path": self.path, "public": ROUTES[self.path] == "public"})
        elif self.path == "/protected" and ROUTES[self.path] == "session":
            return self.reply(302, {}, "/login")
        elif self.path == "/login" and ROUTES[self.path] == "login":
            return self.reply(302, {}, "/oidc/authorize")
        elif self.path == "/oidc/authorize":
            return self.reply(200, {"provider": "local-oidc"})
        return self.reply(404, {})

    def do_POST(self):
        if self.path == "/login":
            market = self.headers.get("x-market")
            role = MARKETS.get(market)
            if not role:
                return self.reply(400, {"error": "unknown-market"})
            if ROLE == "gateway":
                return self.reply(201, upstream("AUTH_BASE_URL", "/login", market))
            if ENV["IDENTITY_SOURCE"] == "fixture":
                return self.reply(200, {"role": role, "source": "fixture"})
            marker = uuid4().hex
            if session_store(f"SET demo:{marker} {role} EX 60 NX") != b"+OK":
                return self.reply(503, {})
            return self.reply(200, {"id": marker, "role": role, "source": ENV["IDENTITY_SOURCE"]})
        if ROLE == "gateway" and self.path == "/session":
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 256:
                return self.reply(400, {})
            marker = json.loads(self.rfile.read(size)).get("id")
            if not isinstance(marker, str) or not re.fullmatch("[0-9a-f]{32}", marker):
                return self.reply(400, {})
            saved = session_store(f"GET demo:{marker}")
            return self.reply(200, {"exists": saved is not None, "role": saved.decode("ascii") if saved else None})
        return self.reply(404, {})


if __name__ == "__main__":
    if (ENV["STAGE"], ENV["REGION"], ENV["SPRING_PROFILES_ACTIVE"]) != ("local", "local", "local"):
        raise SystemExit("The demo requires local stage, region and profile")
    if ENV.get("REDIS_HOST", "127.0.0.1") != "127.0.0.1":
        raise SystemExit("Redis must use a loopback address")
    if ROLE == "gateway":
        local_endpoint("AUTH_BASE_URL")
        if (ENV["REFRESH_ENABLED"], ENV["SIGNAL_PROVIDER"], ENV["APP_CONFIG_SOURCE"]) != ("false", "noop", "local"):
            raise SystemExit("Select the local refresh and signal settings")
        fixtures = Path(".injector-local/redis")
        if (fixtures / "session.ips").read_text().strip() != ENV["REDIS_HOST"] or ENV["REDIS_HOST"] != "127.0.0.1":
            raise SystemExit("Review the local session fixture and Redis endpoint")
        if not isinstance(json.loads((fixtures / "session.variables.json").read_bytes()), dict):
            raise SystemExit("Redis session variables must be an object")
        region = upstream("S3_ENDPOINT_OVERRIDE", "/assets/bootstrap")["region"]
    ThreadingHTTPServer(("127.0.0.1", int(ENV["APP_PORT"])), Handler).serve_forever()
