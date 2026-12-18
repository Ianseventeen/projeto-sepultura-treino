"""Stage 1: shared in-memory counter. Python stdlib only."""
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_lock = threading.Lock()
_value = 0


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _read_body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        return self.rfile.read(n) if n > 0 else b""

    def _send(self, status, obj=None):
        body = b"" if obj is None else json.dumps(obj).encode()
        self.send_response(status)
        if obj is not None:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_GET(self):
        global _value
        self._read_body()
        path = self.path.split("?", 1)[0]
        if path == "/health":
            self._send(200, {"status": "ok"})
        elif path == "/counter":
            with _lock:
                v = _value
            self._send(200, {"value": v})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        global _value
        raw = self._read_body()
        path = self.path.split("?", 1)[0]
        if path == "/counter/increment":
            with _lock:
                _value += 1
                v = _value
            self._send(200, {"value": v})
        elif path == "/_test/reset":
            try:
                data = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                data = None
            n = data.get("value") if isinstance(data, dict) else None
            if not isinstance(n, int) or isinstance(n, bool) or not 0 <= n <= 1000000:
                self._send(400, {"error": "value must be an integer between 0 and 1000000"})
                return
            with _lock:
                _value = n
            self._send(204)
        else:
            self._send(404, {"error": "not found"})


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    Server(("0.0.0.0", port), Handler).serve_forever()
