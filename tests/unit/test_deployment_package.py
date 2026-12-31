"""The deployment package as declared (docs/design/deployment-plan.md): the production compose
file, the secrets list, the proxy's configuration and the monitoring rules. What only a running
stack can show is tested by deploy/test and deploy/bin/verify.sh."""

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Final

import pytest
import yaml

ROOT: Final = Path(__file__).resolve().parents[2]
COMPOSE: Final = yaml.safe_load((ROOT / "compose.prod.yaml").read_text(encoding="utf-8"))
SERVICES: Final[dict[str, Any]] = COMPOSE["services"]
# Every secret a service gets. A new line here is a reviewed decision.
SECRETS: Final = {
    "db": {
        "LEASE_DB_SUPERUSER_PASSWORD",
        "LEASE_DB_MIGRATOR_PASSWORD",
        "LEASE_DB_APP_PASSWORD",
        "LEASE_DB_MAINT_PASSWORD",
        "LEASE_DB_INGEST_PASSWORD",
        "LEASE_DB_BOOTSTRAP_PASSWORD",
        "LEASE_DB_FETCH_PASSWORD",
        "LEASE_DB_MOVER_PASSWORD",
    },
    "api": {
        "LEASE_DB_APP_PASSWORD",
        "LEASE_AUTH_HMAC_KEY",
        "LEASE_EMBEDDER_KEY",
        "LEASE_LLM_API_KEY",
    },
    "worker": {"LEASE_DB_MAINT_PASSWORD"},
    "embedder": {"LEASE_EMBEDDER_KEY"},
    "loader": {"LEASE_DB_INGEST_PASSWORD", "LEASE_EMBEDDER_KEY"},
    "mover": {"LEASE_DB_MOVER_PASSWORD"},
    "proxy": {"LEASE_TLS_KEY"},
    "migrate": {"LEASE_DB_MIGRATOR_PASSWORD"},
    "purge": {"LEASE_DB_MAINT_PASSWORD"},
    "bootstrap": {"LEASE_DB_BOOTSTRAP_PASSWORD"},
    "backfill-embeddings": {"LEASE_DB_MIGRATOR_PASSWORD", "LEASE_EMBEDDER_KEY"},
}
RUNNING: Final = sorted(name for name, s in SERVICES.items() if "profiles" not in s)


def environment(name: str) -> dict[str, str]:
    return dict(SERVICES[name].get("environment") or {})


def test_the_services_are_these_and_no_development_service_is_among_them() -> None:
    assert set(SERVICES) == {
        "db", "api", "worker", "embedder", "stage-a0", "stage-a1", "stage-a2", "loader", "mover",
        "clamd", "proxy", "model-gateway",
        "migrate", "purge", "bootstrap", "backfill-embeddings", "store-tool",
    }  # fmt: skip
    # Never the name of the development project, whose volumes hold other data.
    assert COMPOSE["name"] == "lease-rag-prod"


@pytest.mark.parametrize("name", sorted(SERVICES))
def test_every_service_is_hardened_limited_and_pinned(name: str) -> None:
    service = SERVICES[name]
    assert "build" not in service
    # From the release file, whose lines check-config.sh accepts by digest only.
    assert re.fullmatch(r"\$\{LEASE_IMAGE_[A-Z]+:\?release file\}", service["image"])
    assert service["read_only"] is True
    assert service["cap_drop"] == ["ALL"]
    assert ("cap_add" in service) == (name == "db")
    assert service["security_opt"] == ["no-new-privileges:true"]
    assert service["mem_limit"]
    assert service["pids_limit"] > 0
    assert service["logging"]["options"] == {"max-size": "10m", "max-file": "5"}
    assert service.get("restart") == ("unless-stopped" if name in RUNNING else None)
    assert not service.get("privileged")


@pytest.mark.parametrize("name", sorted(SERVICES))
def test_a_service_gets_its_own_secrets_and_none_through_its_environment(name: str) -> None:
    assert set(SERVICES[name].get("secrets", [])) == SECRETS.get(name, set())
    # Docker writes the environment of a container to its disk (finding of this package).
    assert not [key for key in environment(name) if key.endswith(("PASSWORD", "KEY"))]


def test_every_secret_is_a_file_in_memory_and_in_the_list() -> None:
    lines = (ROOT / "deploy/secrets.list").read_text(encoding="utf-8").splitlines()
    listed = {line.split()[0] for line in lines if line and not line.startswith("#")}
    assert listed == set(COMPOSE["secrets"]) == set().union(*SECRETS.values())
    for name, secret in COMPOSE["secrets"].items():
        assert secret == {"file": f"${{LEASE_SECRETS_DIR:?}}/{name}"}


def test_only_the_proxy_is_published_and_only_the_gateway_has_a_way_out() -> None:
    assert [name for name in SERVICES if "ports" in SERVICES[name]] == ["proxy"]
    open_networks = {
        name for name, n in COMPOSE["networks"].items() if not (n or {}).get("internal")
    }
    assert open_networks == {"edge", "egress"}
    on = {
        network: {name for name, s in SERVICES.items() if network in (s.get("networks") or ())}
        for network in COMPOSE["networks"]
    }
    assert on["edge"] == {"proxy"}
    # Not an internal network: a name the proxy looks up must not be asked outside.
    assert SERVICES["proxy"]["dns"] == ["127.0.0.1"]
    assert on["egress"] == {"model-gateway"}
    assert on["llm"] == {"model-gateway", "api"}
    assert on["scan"] == {"mover", "clamd"}
    assert on["ingest-db"] == {"db", "loader", "mover"}
    for name in ("stage-a0", "stage-a1", "stage-a2", "store-tool"):
        assert SERVICES[name]["network_mode"] == "none"


def test_the_api_runs_in_production_mode() -> None:
    api = environment("api")
    assert api["LEASE_ENVIRONMENT"] == "production"
    assert api["LEASE_DEV_AUTH"] == "false"
    assert api["LEASE_PASSWORD_LOGIN"] == "true"  # noqa: S105 (a switch)
    assert api["LEASE_SESSION_COOKIE_SECURE"] == "true"
    assert api["LEASE_ENABLE_OPENAPI"] == "false"
    # The proxy's one address, not the range (section 5.3).
    assert api["LEASE_TRUSTED_PROXIES"].endswith('/32"]')
    assert api["LEASE_LLM_BASE_URL"].startswith("https://${LEASE_MODEL_HOST:?}")


def test_every_database_client_checks_the_servers_certificate() -> None:
    clients = [name for name in SERVICES if "LEASE_DB_HOST" in environment(name)]
    assert len(clients) == 8
    for name in clients:
        assert environment(name)["LEASE_DB_SSLMODE"] == "verify-full"
        assert environment(name)["PGSSLROOTCERT"]


def test_the_database_takes_no_connection_without_tls() -> None:
    lines = (ROOT / "deploy/db/pg_hba.conf").read_text(encoding="utf-8").splitlines()
    rules = [line.split() for line in lines if line and not line.startswith("#")]
    assert {rule[0] for rule in rules} == {"local", "hostssl"}
    assert {rule[-1] for rule in rules} == {"scram-sha-256"}


def test_uploads_are_always_scanned() -> None:
    # Written out, not a setting: no settings file can turn the scan off.
    assert environment("mover")["LEASE_UPLOAD_SCAN"] == "clamd"
    example = (ROOT / "deploy/settings.env.example").read_text(encoding="utf-8")
    assert "LEASE_UPLOAD_SCAN" not in example


def test_the_proxy_logs_no_query_string_and_sends_the_policy() -> None:
    config = (ROOT / "deploy/proxy/proxy.conf.template").read_text(encoding="utf-8")
    log = config[config.index("log_format") : config.index("access_log")]
    for name in ("$request_uri", "$request ", '$request"', "$args", "$http_", "$uri", "$cookie"):
        assert name not in log
    policies = set(re.findall(r'Content-Security-Policy "([^"]*)"', config))
    assert policies == {
        "default-src 'self'; img-src 'self' blob:; object-src 'none'; base-uri 'none'; "
        "frame-ancestors 'none'; form-action 'self'"
    }
    # Replaced, never appended to: $proxy_add_x_forwarded_for would keep what the client sent.
    assert "proxy_set_header X-Forwarded-For $remote_addr;" in config
    assert "$proxy_add_x_forwarded_for" not in config


# ------------------------------------------------------------------ monitoring
def _monitor() -> Any:
    spec = importlib.util.spec_from_file_location("monitor", ROOT / "deploy/monitoring/monitor.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["monitor"] = module
    spec.loader.exec_module(module)
    return module


monitor: Final = _monitor()
ALARMS: Final = json.loads((ROOT / "deploy/monitoring/alarms.json").read_text(encoding="utf-8"))[
    "alarms"
]
NOW: Final = 1_800_000_000.0
HEALTHY: Final = {
    "application_ready": 1.0,
    "backup_age_hours": 5.0,
    "certificate_days_left": 60.0,
    "cpu_busy_percent": 40.0,
    "disk_used_percent": 40.0,
    "ingestion_jobs_dead": 0.0,
    "memory_used_percent": 70.0,
    "mover_blocked": 0.0,
    "page_image_gb": 2.0,
    "store_full_age_days": 3.0,
}


def history(minutes: int, **changed: float | None) -> list[dict[str, Any]]:
    """One sample a minute for 20 minutes; the last ``minutes`` of them with ``changed``."""
    samples = []
    for back in range(20, -1, -1):
        values: dict[str, Any] = {**HEALTHY, **(changed if back < minutes else {})}
        samples.append(
            {"at": NOW - back * 60, "values": {k: v for k, v in values.items() if v is not None}}
        )
    return samples


def test_nothing_fires_while_all_is_well() -> None:
    assert monitor.firing(history(0), NOW, ALARMS) == []


@pytest.mark.parametrize(
    ("name", "metric", "value", "minutes"),
    [
        ("cpu-high", "cpu_busy_percent", 86.0, 15),
        ("memory-high", "memory_used_percent", 91.0, 5),
        ("disk-high", "disk_used_percent", 81.0, 1),
        ("not-answering", "application_ready", 0.0, 3),
        ("backup-old", "backup_age_hours", 26.1, 1),
        ("full-copy-old", "store_full_age_days", 8.1, 1),
        ("certificate-ends", "certificate_days_left", 20.9, 1),
        ("ingestion-dead", "ingestion_jobs_dead", 1.0, 1),
        ("uploads-blocked", "mover_blocked", 1.0, 10),
        ("page-pictures-large", "page_image_gb", 15.1, 1),
        ("counts-missing", "ingestion_jobs_dead", None, 10),
    ],
)
def test_each_alarm_fires_after_its_time_and_alone(
    name: str, metric: str, value: float | None, minutes: int
) -> None:
    assert monitor.firing(history(minutes, **{metric: value}), NOW, ALARMS) == [name]
    if minutes > 2:
        assert monitor.firing(history(minutes - 2, **{metric: value}), NOW, ALARMS) == []


def test_a_silent_machine_fires_the_no_data_alarm() -> None:
    silent = [sample for sample in history(0) if sample["at"] <= NOW - 6 * 60]
    assert "no-data" in monitor.firing(silent, NOW, ALARMS)


def test_every_alarm_of_the_file_was_made_to_fire_above() -> None:
    assert len(ALARMS) == 12
    assert {alarm["metric"] for alarm in ALARMS} == set(HEALTHY)


def test_a_missing_time_stamp_is_very_old_never_zero(tmp_path: Path) -> None:
    assert monitor.age(tmp_path / "last-success", 3600, NOW) == monitor.NEVER
    (tmp_path / "last-success").write_text("not a number")
    assert monitor.age(tmp_path / "last-success", 3600, NOW) == monitor.NEVER
    (tmp_path / "last-success").write_text(str(int(NOW - 7200)))
    assert monitor.age(tmp_path / "last-success", 3600, NOW) == 2.0


def test_the_mover_line_is_read_as_it_is_written() -> None:
    """The format is the mover's own (ingestion/mover.py, ``_log``)."""
    line = "mover pass: stored=0 duplicate=0 malware=0 damaged=0 upload_again=0 waiting=2 failed=0 "
    line += "removed_files=0 blocked={}"
    assert monitor.mover_blocked(line.format("-"), running=True) == 0.0
    assert monitor.mover_blocked(line.format("scanner_unavailable"), running=True) == 1.0
    assert monitor.mover_blocked("", running=True) == 0.0
    assert monitor.mover_blocked("", running=False) == 1.0
    source = (ROOT / "src/lease_rag/ingestion/mover.py").read_text(encoding="utf-8")
    assert '"mover pass: stored=%d ' in source
    assert "removed_files=%d blocked=%s" in source


def test_failed_answers_are_counted_and_not_quoted() -> None:
    log = (
        "chat answer failed: timeout (timeout)\n"
        "chat answer failed: model_unavailable (status 429)\nsomething else\n"
    )
    assert monitor.chat(log) == {"chat_failed": 2.0, "chat_timeouts": 1.0}
    source = (ROOT / "src/lease_rag/api/chat.py").read_text(encoding="utf-8")
    assert '"chat answer failed: %s (%s)"' in source


def test_what_is_sent_is_numbers_under_fixed_names() -> None:
    config = {"LEASE_OCI_COMPARTMENT_ID": "synthetic"}
    sent = monitor.metric_data(HEALTHY, config, NOW)
    assert {item["name"] for item in sent} == set(HEALTHY)
    for item in sent:
        assert set(item) == {"namespace", "compartmentId", "name", "dimensions", "datapoints"}
        assert item["dimensions"] == {"deployment": "lease-rag"}
        assert all(isinstance(point["value"], float) for point in item["datapoints"])


def test_an_absence_alarm_waits_its_minutes_and_does_not_end_by_itself() -> None:
    """absent(x) says how long Oracle follows an absence; the wait is the pending duration."""
    config = {"LEASE_OCI_REGION": "r", "LEASE_OCI_COMPARTMENT_ID": "c"}
    commands = {a["name"]: c for a, c in zip(ALARMS, monitor.alarm_commands(config), strict=True)}
    for name, minutes in (("no-data", 5), ("counts-missing", 10)):
        assert ".absent(3d)" in commands[name]
        assert f"--pending-duration PT{minutes}M" in commands[name]


def test_the_counts_are_read_without_the_warnings_of_docker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    done = subprocess.CompletedProcess([], 0, stdout="numbers\n", stderr="a warning\n")
    monkeypatch.setattr(monitor.subprocess, "run", lambda *_, **__: done)
    assert monitor.compose("exec") == "numbers\n"
    assert monitor.compose("logs", errors=True) == "numbers\na warning\n"
