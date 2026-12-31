#!/usr/bin/env python3
"""The monitoring script of the host (docs/design/deployment-plan.md section 11).

    monitor.py run               every minute, from lease-rag-monitor.timer: measure, send, evaluate
    monitor.py run --dry-run     measure and print; sends nothing
    monitor.py alarms            prints the commands that create the alarms (runs none of them)

What leaves the machine are NUMBERS under fixed names. Log lines are read here and only counted:
no line, path, identifier or message is sent or printed. Standard library only.

The rules are also evaluated on the machine and a firing one is written to the journal. That is a
second look, not the alarm: a machine that is down says nothing, which is what "no-data" is for.
"""

import argparse
import datetime
import json
import re
import shlex
import shutil
import ssl
import subprocess
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
ALARMS = json.loads((Path(__file__).parent / "alarms.json").read_text(encoding="utf-8"))
ETC = Path("/etc/lease-rag")
# A time stamp that is missing counts as very old, never as zero (section 8.2, step 8).
NEVER = 9999.0
KEEP_MINUTES = 30
CHAT_FAILED = re.compile(r"chat answer failed: ([a-z_]+) \(")
MOVER_BLOCKED = re.compile(r"mover pass: .*blocked=(?!-)[a-z_,]+")


def settings(path: Path) -> dict[str, str]:
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        name, separator, value = line.partition("=")
        if separator and re.fullmatch(r"[A-Z_]+", name):
            values[name] = " ".join(shlex.split(value, comments=True))
    return values


def compose(*arguments: str, errors: bool = False) -> str:
    """Output of a docker compose command on the production file; raises when it fails.
    ``errors``: with its error output (some services log there)."""
    # The project's name is the one in the compose file.
    command = [
        "docker", "compose", "--project-directory", str(ROOT),
        "--env-file", str(ETC / "settings.env"), "--env-file", str(ETC / "release.env"),
        "-f", str(ROOT / "compose.prod.yaml"), *arguments,
    ]  # fmt: skip
    done = subprocess.run(command, capture_output=True, text=True, timeout=14, check=True)
    return done.stdout + (done.stderr if errors else "")


# ------------------------------------------------------------------ measurements
def cpu_busy_percent(seconds: float = 2.0) -> float:
    def read() -> tuple[int, int]:
        fields = [int(x) for x in Path("/proc/stat").read_text().split("\n", 1)[0].split()[1:9]]
        return sum(fields), fields[3] + fields[4]

    total, idle = read()
    time.sleep(seconds)
    total_after, idle_after = read()
    return round(100 * (1 - (idle_after - idle) / max(total_after - total, 1)), 1)


def memory_used_percent(text: str | None = None) -> float:
    lines = (text or Path("/proc/meminfo").read_text()).splitlines()
    value = {line.split(":")[0]: int(line.split()[1]) for line in lines if ":" in line}
    return round(100 * (1 - value["MemAvailable"] / value["MemTotal"]), 1)


def disk_used_percent(paths: tuple[str, ...] = ("/", "/var/lib/docker")) -> float:
    used = [shutil.disk_usage(path) for path in paths if Path(path).exists()]
    return round(max(100 * (1 - disk.free / disk.total) for disk in used), 1)


def application_ready(config: dict[str, str]) -> float:
    """/api/health/ready through the proxy, with the certificate checked for the name."""
    address = config["LEASE_BIND_ADDRESS"]
    done = subprocess.run(
        [
            "curl", "--silent", "--output", "/dev/null", "--write-out", "%{http_code}",
            "--max-time", "8", "--cacert", config["LEASE_TLS_CERT_FILE"],
            "--capath", "/etc/ssl/certs",
            "--resolve", "{}:{}:{}".format(
                config["LEASE_HOST_NAME"], config.get("LEASE_HTTPS_PORT", "443"),
                "127.0.0.1" if address == "0.0.0.0" else address),
            config["LEASE_ORIGIN"] + "/api/health/ready",
        ],
        capture_output=True, text=True, timeout=10, check=False,
    )  # fmt: skip
    return 1.0 if done.stdout == "200" else 0.0


def age(stamp: Path, unit: float, now: float) -> float:
    try:
        return round(max(now - float(stamp.read_text()), 0) / unit, 2)
    except (OSError, ValueError):
        return NEVER


def certificate_days_left(path: Path, now: float) -> float:
    decoded = ssl._ssl._test_decode_cert(str(path))  # type: ignore[attr-defined]
    return round((ssl.cert_time_to_seconds(decoded["notAfter"]) - now) / 86400, 1)


def ingestion() -> dict[str, float]:
    output = compose("exec", "-T", "worker", "sh", "/lease/with-secrets.sh", "python", "-m",
                     "lease_rag.infrastructure.counts")  # fmt: skip
    counts = json.loads(output.strip().splitlines()[-1])
    return {
        "ingestion_jobs_dead": float(counts["jobs_dead"]),
        "ingestion_jobs_failed": float(counts["jobs_failed"]),
        "versions_attention": float(counts["versions_attention"]),
        "page_image_gb": round(counts["page_image_bytes"] / 1e9, 3),
    }


def chat(log: str) -> dict[str, float]:
    codes = CHAT_FAILED.findall(log)
    return {"chat_failed": float(len(codes)), "chat_timeouts": float(codes.count("timeout"))}


def mover_blocked(log: str, running: bool) -> float:
    """The mover writes a line for a pass with something waiting, and a warning with the reason
    when that pass is blocked. A mover that does not run moves nothing either."""
    return 1.0 if not running or MOVER_BLOCKED.search(log) else 0.0


def measure(config: dict[str, str], since: float, now: float) -> dict[str, float]:
    """Every metric that could be measured. One that failed is left out (its alarm is "absent"),
    and only its name and the class of the error are printed."""
    state = Path(config["LEASE_STATE_DIR"])
    window = datetime.datetime.fromtimestamp(since, datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    def logs(service: str) -> str:
        return compose(
            "logs", "--no-color", "--no-log-prefix", "--since", window, service, errors=True
        )

    def uploads() -> dict[str, float]:
        running = "mover" in compose("ps", "--services", "--status", "running").split()
        return {"mover_blocked": mover_blocked(logs("mover") if running else "", running)}

    # The CPU first and alone: the other parts would raise what it measures. They run together, so
    # one that hangs costs at most its own time limit (two calls of compose, 28 s): with the 2 s
    # before and the 15 s of send() that is less than the 55 s of the unit.
    first: dict[str, Callable[[], dict[str, float]]] = {
        "cpu": lambda: {"cpu_busy_percent": cpu_busy_percent()},
    }
    parts: dict[str, Callable[[], dict[str, float]]] = {
        "memory": lambda: {"memory_used_percent": memory_used_percent()},
        "disk": lambda: {"disk_used_percent": disk_used_percent()},
        "application": lambda: {"application_ready": application_ready(config)},
        "backup": lambda: {
            "backup_age_hours": age(state / "last-success", 3600, now),
            "store_full_age_days": age(state / "last-full", 86400, now),
        },
        "certificate": lambda: {
            "certificate_days_left": certificate_days_left(Path(config["LEASE_TLS_CERT_FILE"]), now)
        },
        "ingestion": ingestion,
        "chat": lambda: chat(logs("api")),
        "uploads": uploads,
    }
    values: dict[str, float] = {}
    for group in (first, parts):
        with ThreadPoolExecutor(len(group)) as pool:
            running = {name: pool.submit(part) for name, part in group.items()}
        for name, result in running.items():
            try:
                values.update(result.result())
            except Exception as error:  # one failing part must not stop the others
                print(f"not measured: {name} ({type(error).__name__})", file=sys.stderr)
    return values


# ------------------------------------------------------------------ rules
def firing(history: list[dict[str, Any]], now: float, alarms: list[dict[str, Any]]) -> list[str]:
    """The alarms whose rule held for their whole time. ``history``: [{"at": …, "values": …}]."""
    names = []
    for alarm in alarms:
        start = now - alarm["minutes"] * 60
        recent = [
            (sample["at"], sample["values"][alarm["metric"]])
            for sample in history
            if sample["at"] > start and alarm["metric"] in sample["values"]
        ]
        if alarm.get("absent"):
            known = any(sample["at"] <= start for sample in history)
            if known and not recent:
                names.append(alarm["name"])
            continue
        # One value a minute; one may be missing. A short burst does not fire a long rule.
        if len(recent) < max(alarm["minutes"] - 1, 1):
            continue
        if all(
            value > alarm["above"] if "above" in alarm else value < alarm["below"]
            for _, value in recent
        ):
            names.append(alarm["name"])
    return names


def metric_data(values: dict[str, float], config: dict[str, str], now: float) -> list[Any]:
    at = datetime.datetime.fromtimestamp(now, datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return [
        {
            "namespace": ALARMS["namespace"],
            "compartmentId": config["LEASE_OCI_COMPARTMENT_ID"],
            "name": name,
            "dimensions": {"deployment": "lease-rag"},
            "datapoints": [{"timestamp": at, "value": value}],
        }
        for name, value in sorted(values.items())
    ]


def send(values: dict[str, float], config: dict[str, str], now: float) -> None:
    region = config["LEASE_OCI_REGION"]
    subprocess.run(
        [
            "oci", "monitoring", "metric-data", "post", "--auth", "instance_principal",
            "--region", region, "--endpoint", f"https://telemetry-ingestion.{region}.oraclecloud.com",
            "--metric-data", json.dumps(metric_data(values, config, now)),
        ],
        capture_output=True, timeout=15, check=True,
    )  # fmt: skip


def query(alarm: dict[str, Any]) -> str:
    if alarm.get("absent"):
        # The argument is how long an absence is followed at all (3 days at most), not how long to
        # wait: after it the alarm would go back to OK while nothing arrives. The wait is
        # --pending-duration below.
        return f"{alarm['metric']}[1m].absent(3d)"
    if "above" in alarm:
        return f"{alarm['metric']}[1m].max() > {alarm['above']}"
    return f"{alarm['metric']}[1m].max() < {alarm['below']}"


def alarm_commands(config: dict[str, str]) -> list[str]:
    """For the project lead to read and run once (runbook step 13). TOPIC_ID stays to be filled."""
    commands = []
    for alarm in ALARMS["alarms"]:
        commands.append(
            shlex.join([
                "oci", "monitoring", "alarm", "create",
                "--region", config["LEASE_OCI_REGION"],
                "--compartment-id", config["LEASE_OCI_COMPARTMENT_ID"],
                "--metric-compartment-id", config["LEASE_OCI_COMPARTMENT_ID"],
                "--namespace", ALARMS["namespace"],
                "--display-name", f"lease-rag {alarm['name']}",
                "--query-text", query(alarm),
                "--pending-duration", f"PT{alarm['minutes']}M",
                "--severity", alarm["severity"],
                "--body", alarm["text"],
                "--is-enabled", "true",
            ]) + ' --destinations "[\\"$TOPIC_ID\\"]"'
        )  # fmt: skip
    return commands


def run(config: dict[str, str], dry: bool) -> int:
    now = time.time()
    state = Path(config["LEASE_STATE_DIR"]) / "monitor.json"
    try:
        history = json.loads(state.read_text())
    except (OSError, ValueError):
        history = []
    # From the last run on, so no log line is counted twice and none is missed after a pause.
    since = max(history[-1]["at"] if history else 0, now - KEEP_MINUTES * 60)
    values = measure(config, since if history else now - 60, now)
    print(json.dumps(values, sort_keys=True))
    history = [s for s in history if s["at"] > now - KEEP_MINUTES * 60]
    history.append({"at": now, "values": values})
    alarms = firing(history, now, ALARMS["alarms"])
    for name in alarms:
        print(f"ALARM {name}", file=sys.stderr)
    if dry:
        return 0
    new = state.with_suffix(".new")
    new.write_text(json.dumps(history))
    new.replace(state)
    try:
        send(values, config, now)
    except (subprocess.SubprocessError, OSError) as error:
        # The command holds identifiers: the class only. "no-data" tells the lead.
        print(f"not sent ({type(error).__name__})", file=sys.stderr)
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Monitoring of the Lease-RAG host")
    parser.add_argument("command", choices=("run", "alarms"))
    parser.add_argument("--dry-run", action="store_true")
    arguments = parser.parse_args()
    config = settings(ETC / "settings.env")
    if arguments.command == "alarms":
        print("\n\n".join(alarm_commands(config)))
        return 0
    return run(config, arguments.dry_run)


if __name__ == "__main__":
    sys.exit(main())
