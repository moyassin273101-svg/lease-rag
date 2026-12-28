"""T16: the Stage A sandboxes, as declared in ``compose.yaml`` and ``Dockerfile.ingest``.

No network, no credential, a read-only root file system, a tmpfs work directory, no capability,
and no volume but the scratch directory (ADR-0004, ADR-0009). The CI smoke run starts these
services for real; this test keeps the declaration from drifting.
"""

import re
from pathlib import Path
from typing import Any, Final

import pytest
import yaml

ROOT: Final = Path(__file__).resolve().parents[2]
SANDBOXES: Final = ("stage-a0", "stage-a1", "stage-a2")


def services() -> dict[str, Any]:
    compose = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))
    return dict(compose["services"])


def environment(service: dict[str, Any]) -> dict[str, str]:
    return dict(service.get("environment") or {})


@pytest.mark.parametrize("name", SANDBOXES)
def test_t16_sandbox_is_isolated(name: str) -> None:
    service = services()[name]
    assert service["network_mode"] == "none"
    assert "networks" not in service
    assert "ports" not in service
    assert service["read_only"] is True
    assert service["cap_drop"] == ["ALL"]
    assert service["security_opt"] == ["no-new-privileges:true"]
    assert any(str(entry).startswith("/tmp") for entry in service["tmpfs"])  # noqa: S108
    assert service["volumes"] == ["lease-rag-scratch:/scratch"]  # no store, no source, no socket
    assert "depends_on" not in service  # it does not know the database exists
    assert "env_file" not in service
    assert set(environment(service)) == {"LEASE_SCRATCH_DIR"}
    assert service["image"] == "lease-rag-ingest:local"
    assert service["command"] == ["python", "-m", "lease_rag.ingestion.sandbox", name[-2:]]
    assert service["pids_limit"] > 0
    assert service["mem_limit"]


def test_each_ingestion_service_gets_one_credential_only() -> None:
    all_services = services()
    passwords = {
        name: sorted(key for key in environment(service) if key.endswith(("PASSWORD", "KEY")))
        for name, service in all_services.items()
    }
    # One database credential; the embedder key (P-16) opens no data, only the embedder.
    assert passwords["loader"] == ["LEASE_DB_INGEST_PASSWORD", "LEASE_EMBEDDER_KEY"]
    assert passwords["register"] == ["LEASE_DB_FETCH_PASSWORD"]
    for name in SANDBOXES:
        assert passwords[name] == []
    # The fetch and ingest passwords reach no other service (the db service creates the roles).
    for name, keys in passwords.items():
        if name not in ("loader", "db"):
            assert "LEASE_DB_INGEST_PASSWORD" not in keys, name
        if name not in ("register", "db"):
            assert "LEASE_DB_FETCH_PASSWORD" not in keys, name
        if name not in ("embedder", "loader", "api", "backfill-embeddings"):
            assert "LEASE_EMBEDDER_KEY" not in keys, name
        if name not in ("mover", "db"):
            assert "LEASE_DB_MOVER_PASSWORD" not in keys, name
    # P-23: the mover holds its own password and no other; the scanner holds none.
    assert passwords["mover"] == ["LEASE_DB_MOVER_PASSWORD"]
    assert passwords["clamd"] == []
    assert passwords["clamav-update"] == []
    # The backfill tool (P-16) writes embeddings as the migrator, like the seed, and asks the
    # embedder for them.
    assert passwords["backfill-embeddings"] == ["LEASE_DB_MIGRATOR_PASSWORD", "LEASE_EMBEDDER_KEY"]
    assert all_services["backfill-embeddings"]["profiles"] == ["tools"]


def test_the_loader_reads_the_store_and_cannot_write_it() -> None:
    all_services = services()
    assert "lease-rag-store:/store:ro" in all_services["loader"]["volumes"]
    assert all_services["loader"]["read_only"] is True
    assert all_services["register"]["read_only"] is True
    assert all_services["register"]["profiles"] == ["tools"]


def test_the_loader_and_the_registrar_reach_the_database_and_nothing_else() -> None:
    """ADR-0007: no route out for the services that hold an ingestion credential. P-16: the
    loader also reaches the embedder, on a second internal network."""
    compose = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))
    assert compose["networks"]["ingest-db"] == {"internal": True}
    assert compose["networks"]["embed"] == {"internal": True}
    assert compose["networks"]["scan"] == {"internal": True}
    expected = {
        "loader": ["ingest-db", "embed"],
        "register": ["ingest-db"],
        "embedder": ["embed"],
        "mover": ["ingest-db", "scan"],
        "clamd": ["scan"],
    }
    for name, networks in expected.items():
        service = compose["services"][name]
        assert service["networks"] == networks, name
        assert "network_mode" not in service
        assert "ports" not in service
    assert compose["services"]["db"]["networks"] == ["default", "ingest-db"]
    assert compose["services"]["api"]["networks"] == ["default", "embed"]
    assert compose["services"]["backfill-embeddings"]["networks"] == ["default", "embed"]
    # Development only, started by hand: the one service that fetches the signatures.
    assert compose["services"]["clamav-update"]["networks"] == ["default"]
    assert compose["services"]["clamav-update"]["profiles"] == ["tools"]
    reaching = {"db", "loader", "register", "embedder", "api", "backfill-embeddings"}
    reaching |= {"mover", "clamd", "clamav-update"}
    others = set(compose["services"]) - reaching
    assert all("networks" not in compose["services"][name] for name in others)


def test_ingest_image_matches_the_api_base_and_is_not_root() -> None:
    api = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    ingest = (ROOT / "Dockerfile.ingest").read_text(encoding="utf-8")
    base = re.compile(r"^FROM (\S+)", re.MULTILINE)
    api_bases, ingest_bases = set(base.findall(api)), set(base.findall(ingest))
    assert len(api_bases) == 1  # one pinned base, so Dependabot moves both files together
    assert ingest_bases == api_bases
    assert re.fullmatch(r"python:3\.12-slim@sha256:[0-9a-f]{64}", api_bases.pop())
    assert re.search(r"^USER 10001:10001$", ingest, re.MULTILINE)
    assert "--require-hashes" in ingest
    # Tesseract and its models come from the distribution at build time; nothing is fetched at
    # run time (the sandboxes have no network anyway).
    assert "tesseract-ocr tesseract-ocr-ara tesseract-ocr-eng" in ingest
    for word in ("curl", "wget", "ADD http", "TESSDATA_PREFIX"):
        assert word not in ingest


def test_embedder_image_matches_the_api_base_is_offline_and_not_root() -> None:
    """P-16 (ADR-0013): same pinned base, hash-locked packages, verified model files, offline at
    run time, non-root, read-only in compose."""
    api = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    embedder = (ROOT / "Dockerfile.embedder").read_text(encoding="utf-8")
    base = re.compile(r"^FROM (\S+)", re.MULTILINE)
    # "scratch": the empty stage that a CI build replaces with its verified model cache.
    assert set(base.findall(embedder)) - {"scratch"} == set(base.findall(api))
    assert re.search(r"^USER 10001:10001$", embedder, re.MULTILINE)
    assert "--require-hashes" in embedder
    assert "fetch_model.py /tmp/model.lock /model /cache" in embedder
    for setting in ("HF_HUB_OFFLINE=1", "TRANSFORMERS_OFFLINE=1"):
        assert setting in embedder
    service = services()["embedder"]
    assert service["read_only"] is True
    assert service["cap_drop"] == ["ALL"]
    assert "ports" not in service


def test_f126_the_chat_model_of_compose_is_none_or_a_development_fake() -> None:
    """F-126: compose passes LEASE_LLM_PROVIDER through (default none) only to an API that runs
    as development, where the settings allow the fake; no other service gets a chat model."""
    for name, service in services().items():
        env = environment(service)
        if name == "api":
            assert env["LEASE_LLM_PROVIDER"] == "${LEASE_LLM_PROVIDER:-none}"
            assert env["LEASE_ENVIRONMENT"] == "development"
        else:
            assert "LEASE_LLM_PROVIDER" not in env, name


def test_p19_only_the_api_gets_the_chat_model_settings_and_the_key_is_never_written() -> None:
    """P-19: the API gets the hosted-model settings from the environment; the key comes from the
    --env-file only (an interpolation with an empty default, never a value in compose.yaml), and
    no other service sees any LEASE_LLM_ variable."""
    expected = {
        "LEASE_LLM_PROVIDER": "${LEASE_LLM_PROVIDER:-none}",
        "LEASE_LLM_BASE_URL": "${LEASE_LLM_BASE_URL:-}",
        "LEASE_LLM_MODEL": "${LEASE_LLM_MODEL:-}",
        "LEASE_LLM_TIMEOUT_SECONDS": "${LEASE_LLM_TIMEOUT_SECONDS:-60}",
        "LEASE_LLM_MAX_TOKENS": "${LEASE_LLM_MAX_TOKENS:-600}",
        "LEASE_LLM_ZERO_DATA_RETENTION": "${LEASE_LLM_ZERO_DATA_RETENTION:-true}",
        "LEASE_LLM_TOOLS": "${LEASE_LLM_TOOLS:-true}",
        "LEASE_LLM_API_KEY": "${LEASE_LLM_API_KEY:-}",
    }
    for name, service in services().items():
        llm = {k: v for k, v in environment(service).items() if k.startswith("LEASE_LLM_")}
        assert llm == (expected if name == "api" else {}), name


def test_the_long_running_services_come_back_after_a_restart_of_docker() -> None:
    """A stack that is half up loops: the loader and the mover need the database, the frontend
    needs the API. The one-shot tools never restart."""
    all_services = services()
    running = ("db", "api", "worker", "loader", "mover", "embedder", "clamd", *SANDBOXES)
    for name in running:
        assert all_services[name]["restart"] == "unless-stopped", name
    for name in set(all_services) - set(running):
        assert all_services[name].get("restart", "no") == "no", name


def _targets(service: dict[str, Any]) -> dict[str, str]:
    """Volume source -> "target[:mode]" of one service."""
    return dict(str(entry).split(":", 1) for entry in service.get("volumes") or [])


def test_p23_the_quarantine_is_shared_by_the_api_and_the_mover_only() -> None:
    all_services = services()
    holders = {
        name
        for name, service in all_services.items()
        if "lease-rag-quarantine" in _targets(service)
    }
    assert holders == {"api", "mover"}
    for name in holders:
        assert _targets(all_services[name])["lease-rag-quarantine"] == "/quarantine"
    api = environment(all_services["api"])
    assert api["LEASE_UPLOAD_QUARANTINE_DIR"] == "/quarantine"
    # The image creates the directory for the service user, so the volume starts as its own.
    for dockerfile in ("Dockerfile", "Dockerfile.ingest"):
        text = (ROOT / dockerfile).read_text(encoding="utf-8")
        assert re.search(r"chown 10001:10001 [^\n]*/quarantine", text), dockerfile


def test_p23_the_api_cannot_write_the_store_and_only_the_mover_and_the_registrar_can() -> None:
    all_services = services()
    writers = set()
    for name, service in all_services.items():
        target = _targets(service).get("lease-rag-store")
        if target is not None and not target.endswith(":ro"):
            writers.add(name)
    assert writers == {"mover", "register"}
    assert "lease-rag-store" not in _targets(all_services["api"])
    assert "lease-rag-scratch" not in _targets(all_services["mover"])


def test_p23_the_mover_is_confined_and_scans_by_default() -> None:
    mover = services()["mover"]
    assert mover["image"] == "lease-rag-ingest:local"
    assert mover["command"] == ["python", "-m", "lease_rag.ingestion.mover"]
    assert mover["read_only"] is True
    assert mover["cap_drop"] == ["ALL"]
    assert mover["security_opt"] == ["no-new-privileges:true"]
    assert "ports" not in mover
    env = environment(mover)
    assert env["LEASE_UPLOAD_SCAN"] == "${LEASE_UPLOAD_SCAN:-clamd}"
    assert env["LEASE_ENVIRONMENT"] == "development"  # the only place where "off" is accepted
    # No other service is told to skip the scan.
    for name, service in services().items():
        if name != "mover":
            assert "LEASE_UPLOAD_SCAN" not in environment(service), name


@pytest.mark.parametrize("name", ["clamd", "clamav-update"])
def test_p23_the_scanner_sees_no_contract_and_no_credential(name: str) -> None:
    service = services()[name]
    assert re.fullmatch(r"clamav/clamav:[0-9.]+_base@sha256:[0-9a-f]{64}", service["image"])
    assert "build" not in service
    assert "env_file" not in service
    assert environment(service) == {}
    assert "ports" not in service
    assert service["read_only"] is True
    assert service["cap_drop"] == ["ALL"]
    assert service["security_opt"] == ["no-new-privileges:true"]
    assert service["user"] == "clamav"
    assert service["mem_limit"]
    assert service["pids_limit"] > 0
    # Its configuration and its signatures; no volume that ever holds a contract.
    sources = set(_targets(service))
    assert sources == {f"./docker/clamav/{service['entrypoint'][0]}.conf", "lease-rag-clamav-db"}


def test_p23_clamd_reads_its_signatures_and_refuses_what_it_could_not_scan() -> None:
    clamd = services()["clamd"]
    assert clamd["profiles"] == ["scan"]
    assert _targets(clamd)["lease-rag-clamav-db"] == "/var/lib/clamav:ro"
    assert _targets(clamd)["./docker/clamav/clamd.conf"] == "/etc/lease/clamd.conf:ro"
    assert clamd["entrypoint"][0] == "clamd"  # not the image's init script, which runs freshclam
    lines = (ROOT / "docker/clamav/clamd.conf").read_text(encoding="utf-8").splitlines()
    options = dict(line.split(None, 1) for line in lines if line and not line.startswith("#"))
    assert options["TCPSocket"] == "3310"
    assert options["ConcurrentDatabaseReload"] == "no"
    assert options["AlertExceedsMax"] == "yes"
    assert options["StreamMaxLength"] == "25M"  # above the 20 MB of an upload
    # Its health is asked over its own protocol; the one-shot updater has no check.
    assert "zPING" in clamd["healthcheck"]["test"][1]
    assert services()["clamav-update"]["healthcheck"] == {"disable": True}
    assert "LocalSocket" not in options
    assert "LogFile" not in options
