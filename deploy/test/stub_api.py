"""LOCAL TEST: stands in for the API behind the proxy (proxy.sh). /echo gives back the headers it
got; /chat streams; /chat?gap=N is silent for N seconds in between; /broken closes the line."""

import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_: object) -> None:
        pass

    def do_GET(self) -> None:
        url = urlsplit(self.path)
        if url.path == "/broken":
            self.close_connection = True
            return
        if url.path == "/chat":
            gap = float(parse_qs(url.query).get("gap", ["1"])[0])
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            self.end_headers()
            for wait in (0, 1, gap):
                time.sleep(wait)
                self.wfile.write(b"data: piece\n\n")
                self.wfile.flush()
            self.close_connection = True
            return
        body = json.dumps({"path": self.path, "headers": dict(self.headers)}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_POST = do_GET


ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
