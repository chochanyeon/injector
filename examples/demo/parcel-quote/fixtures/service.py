"""Serve the parcel demo's synthetic token or rate responses on loopback."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os


TOKEN = "parcel-example-only"
RATES = {"/rates/local": 800, "/rates/regional": 1200}


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, body):
        payload = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        if self.server.role != "token" or self.path != "/token":
            return self.reply(404, {"error": "route_not_found"})
        length = self.headers.get("Content-Length", "")
        if (not length.isdecimal() or int(length) != len(b"grant_type=client_credentials")
                or self.rfile.read(int(length)) != b"grant_type=client_credentials"):
            return self.reply(400, {"error": "invalid_grant"})
        self.reply(200, {"access_token": TOKEN, "token_type": "Bearer"})

    def do_GET(self):
        if self.path == "/health":
            return self.reply(200, {"status": "ready"})
        if self.server.role != "carrier" or self.path not in RATES:
            return self.reply(404, {"error": "route_not_found"})
        if self.headers.get("Authorization") != f"Bearer {TOKEN}":
            return self.reply(401, {"error": "fixture_token_required"})
        self.reply(200, {"baseCents": RATES[self.path]})


if __name__ == "__main__":
    with ThreadingHTTPServer(("127.0.0.1", int(os.environ["FIXTURE_PORT"])), Handler) as server:
        server.role = os.environ["FIXTURE_ROLE"]
        server.serve_forever()
