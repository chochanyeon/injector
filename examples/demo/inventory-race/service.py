"""A disposable service for exercising the reviewed inventory invariant."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from socketserver import TCPServer
from threading import Barrier, Lock


DEFECT = ""
stock = 10
events = []
lock = Lock()
first_wave = Barrier(16, timeout=5)
received = 0


class Server(ThreadingHTTPServer):
    request_queue_size = 64

    def server_bind(self):
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, value):
        body = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            self.reply(200, {"status": "ready"})
        elif self.path == "/state":
            with lock:
                state = {"stock": stock, "events": len(events), "uniqueEvents": len(set(events))}
            self.reply(200, state)
        else:
            self.send_error(404)

    def do_POST(self):
        global stock, received
        if self.path != "/orders":
            self.send_error(404)
            return
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        with lock:
            received += 1
            operation = received
            racing = DEFECT == "oversell" and operation <= first_wave.parties
            available = stock
            if not racing and available:
                stock -= 1
                events.extend([operation] * (2 if DEFECT == "duplicate" else 1))
        if racing:
            first_wave.wait()
            with lock:
                stock = available - 1
                events.append(operation)
        if DEFECT == "lost-response" and operation == 1:
            self.close_connection = True
            return
        self.reply(201 if available else 409, {"accepted": bool(available)})


if __name__ == "__main__":
    with Server(("127.0.0.1", int(os.environ["APP_PORT"])), Handler) as server:
        server.serve_forever()
