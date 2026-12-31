"""LOCAL TEST: a person's way through the application, over the proxy (see local.sh).

    journey.py <origin> <certificate> <temporary password> <directory with synthetic PDFs>

Changes the first administrator's temporary password, adds a city, uploads every PDF (and a file
the stand-in scanner calls malware), waits until they are read, opens a contract and a page
picture. Prints one line a step; stops at the first that is not as expected."""

import contextlib
import hashlib
import http.client
import json
import secrets
import socket
import ssl
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

origin, certificate, temporary, directory = sys.argv[1:5]
where = urlsplit(origin)
cookie = ""


class Connection(http.client.HTTPSConnection):
    def connect(self) -> None:  # the name is not in any DNS: the address is the loopback
        context = ssl.create_default_context(cafile=certificate)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        raw = socket.create_connection(("127.0.0.1", self.port), self.timeout)
        self.sock = context.wrap_socket(raw, server_hostname=self.host)


def call(method: str, path: str, body: Any = None, content_type: str = "application/json",
         **headers: str) -> tuple[int, http.client.HTTPMessage, bytes]:  # fmt: skip
    connection = Connection(where.hostname or "", where.port or 443, timeout=60)
    data = body if isinstance(body, bytes) or body is None else json.dumps(body).encode()
    sent = {"Origin": origin, "Cookie": cookie, "Content-Type": content_type, **headers}
    # Refused before the whole body was sent: the answer is there to read.
    with contextlib.suppress(BrokenPipeError, ConnectionResetError):
        connection.request(method, "/api" + path, data, sent)
    answer = connection.getresponse()
    return answer.status, answer.headers, answer.read()


def expect(what: str, good: bool, seen: object = "") -> None:
    print(f"{'pass' if good else 'FAIL'}  {what}" + ("" if good else f": {seen}"), flush=True)
    if not good:
        sys.exit(1)


def sign_in(password: str) -> tuple[int, http.client.HTTPMessage]:
    global cookie
    status, headers, _ = call("POST", "/auth/login", {"username": "admin", "password": password})
    cookie = headers.get("Set-Cookie", "").split(";")[0]
    return status, headers


status, headers = sign_in(temporary)
flags = headers.get("Set-Cookie", "").lower()
expect("sign in with the temporary password", status == 200, status)
expect(
    "cookie: Secure, HttpOnly, SameSite=Strict, path /api",
    all(flag in flags for flag in ("secure", "httponly", "samesite=strict", "path=/api")),
    flags.split(";", 1)[-1],
)
password = secrets.token_urlsafe(18)
status, headers, _ = call(
    "POST", "/auth/password", {"current_password": temporary, "new_password": password}
)
cookie = headers.get("Set-Cookie", "").split(";")[0]
expect("change the password", status == 204, status)
status, _, body = call("GET", "/me")
expect("read the own profile", status == 200, status)

status, _, body = call(
    "POST", "/admin/cities", {"code": "TESTCITY", "name": "Test City", "name_ar": "مدينة الاختبار"}
)
expect("add a city", status == 201, status)
city = json.loads(body)["id"]


def upload(content: bytes) -> tuple[int, bytes]:
    edge = secrets.token_hex(16)
    parts = [("kind", "new"), ("city_id", city)]
    form = "".join(
        f'--{edge}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'
        for name, value in parts
    )
    form += (
        f'--{edge}\r\nContent-Disposition: form-data; name="file"; filename="synthetic.pdf"\r\n'
        "Content-Type: application/pdf\r\n\r\n"
    )
    whole = form.encode() + content + f"\r\n--{edge}--\r\n".encode()
    status, _, body = call("POST", "/uploads", whole, f"multipart/form-data; boundary={edge}")
    return status, body


files = sorted(Path(directory).glob("*.pdf"))
expect("there are synthetic PDFs", bool(files))
uploads = {}
for file in files:
    status, body = upload(file.read_bytes())
    expect(f"upload {file.name}", status == 202, (status, body[:200]))
    uploads[json.loads(body)["id"]] = file.name
status, body = upload(b"%PDF-1.7 LEASE-TEST-MALWARE " + secrets.token_bytes(8))
expect("upload a file the stand-in scanner refuses", status == 202, status)
bad = json.loads(body)["id"]

status, body = upload(b"%PDF-1.7 " + bytes(22 * 1024 * 1024))
expect("22 MB on the upload route: 413 as JSON", status == 413 and b'"code"' in body, status)
status, _, body = call("POST", "/search", b"x" * (2 * 1024 * 1024))
expect("2 MB on another route: 413 as JSON", status == 413 and b"payload_too_large" in body, status)

end = time.time() + 300
states: dict[str, str] = {}
while time.time() < end:
    states = {
        key: json.loads(call("GET", f"/uploads/{key}")[2])["state"] for key in [*uploads, bad]
    }
    if not {"received", "processing", "queued"} & set(states.values()):
        break
    time.sleep(3)
print("      states:", sorted(states.values()))
waiting = {"received", "processing", "queued"} & set(states.values())
expect("every file was processed within 5 minutes", not waiting, sorted(waiting))
expect("the refused file is rejected", states[bad] == "rejected", states[bad])
expect("the others were read", all(states[key] != "rejected" for key in uploads), states)

status, _, body = call("GET", "/contracts?limit=10")
contracts = json.loads(body)["items"] if status == 200 else []
expect("the uploaded contracts are listed", len(contracts) > 0, (status, len(contracts)))
status, headers, picture = call("GET", f"/contracts/{contracts[0]['id']}/pages/1/image")
expect(
    "a page picture, never stored",
    status == 200 and picture[:4] == b"\x89PNG" and "no-store" in headers["Cache-Control"],
    status,
)
print("      picture:", hashlib.sha256(picture).hexdigest()[:12], len(picture), "bytes")
status, _, _ = call("POST", "/auth/logout")
expect("sign out", status == 204, status)
