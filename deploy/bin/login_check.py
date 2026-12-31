"""Part of the restore test (restore-test.sh), run inside the API's container.

ping     the API answers
prepare  reads the synthetic person's password from standard input and prints its hash
login    reads it the same way, signs the person in and reads the person's own profile

The password is made by restore-test.sh, only for the throwaway copy. It is written nowhere.
"""

import json
import os
import sys
import urllib.request

API = "http://127.0.0.1:8000"


def call(path: str, body: dict[str, str] | None = None, cookie: str = "") -> tuple[int, str, str]:
    # Not from the application's settings: those need its secrets, which this shell does not get.
    origin = json.loads(os.environ["LEASE_TRUSTED_ORIGINS"])[0]
    headers = {"Origin": origin, "Content-Type": "application/json"}
    if cookie:
        headers["Cookie"] = cookie
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(API + path, data=data, headers=headers)  # noqa: S310
    with urllib.request.urlopen(request, timeout=30) as answer:  # noqa: S310
        return answer.status, answer.read().decode(), answer.headers.get("Set-Cookie", "")


def main(command: str) -> int:
    if command == "ping":
        return 0 if call("/health/live")[0] == 200 else 1
    if command == "prepare":
        from lease_rag.services.passwords import hash_password

        print(hash_password(sys.stdin.read()))
        return 0
    credentials = {"username": "restore-test", "password": sys.stdin.read()}
    _, _, cookie = call("/auth/login", credentials)
    _, profile, _ = call("/me", cookie=cookie.split(";")[0])
    if json.loads(profile).get("display_name") != "Restore test (synthetic)":
        print("the profile is not the synthetic person's", file=sys.stderr)
        return 1
    print("the application runs on the restored database; a synthetic person signed in")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
