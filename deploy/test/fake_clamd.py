"""A stand-in for clamd in the LOCAL test: its protocol, no scan (see compose.test.yaml)."""

import datetime
import socketserver


class Handler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        command = b""
        while not command.endswith(b"\0"):
            byte = self.rfile.read(1)
            if not byte:
                return
            command += byte
        if command == b"zPING\0":
            self.wfile.write(b"PONG\0")
        elif command == b"zVERSION\0":
            now = datetime.datetime.now(datetime.UTC).strftime("%a %b %d %H:%M:%S %Y")
            self.wfile.write(f"ClamAV 0.0.0-test/1/{now}\0".encode())
        elif command == b"zINSTREAM\0":
            content = b""
            while size := int.from_bytes(self.rfile.read(4), "big"):
                content += self.rfile.read(size)
            bad = b"LEASE-TEST-MALWARE" in content
            self.wfile.write(b"stream: Test.Marker FOUND\0" if bad else b"stream: OK\0")


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True


if __name__ == "__main__":
    Server(("0.0.0.0", 3310), Handler).serve_forever()
