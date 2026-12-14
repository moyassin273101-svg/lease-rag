"""Shared fixtures. Tests use no database, no network, and no contract data."""

import os
from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from lease_rag.config import Settings
from lease_rag.main import create_app


@pytest.fixture(autouse=True)
def _clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """No LEASE_ variable from the developer's shell reaches a test."""
    for name in list(os.environ):
        if name.startswith("LEASE_"):
            monkeypatch.delenv(name)


@pytest.fixture
def app() -> FastAPI:
    return create_app(Settings(environment="test"))


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client
