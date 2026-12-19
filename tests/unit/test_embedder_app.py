"""P-16: the embedder's HTTP surface without a model (docs/design/phase6-plan.md section 3)."""

import logging
from collections.abc import Sequence

import pytest
from fastapi.testclient import TestClient

from lease_rag.embedder.app import KEY_HEADER, MAX_CHARS, MAX_TEXTS, Kind, create_app

KEY = "k" * 40


class StubEncoder:
    name = "stub-model"
    dimension = 3

    def __init__(self) -> None:
        self.calls: list[tuple[Kind, list[str]]] = []

    def encode(self, kind: Kind, texts: Sequence[str]) -> list[list[float]]:
        self.calls.append((kind, list(texts)))
        return [[1.0, 0.0, 0.0] for _ in texts]


@pytest.fixture
def stub() -> StubEncoder:
    return StubEncoder()


@pytest.fixture
def client(stub: StubEncoder) -> TestClient:
    return TestClient(create_app(stub, KEY))


def test_texts_become_vectors_of_the_model(client: TestClient, stub: StubEncoder) -> None:
    response = client.post(
        "/embed", json={"kind": "query", "texts": ["عقد", "إيجار"]}, headers={KEY_HEADER: KEY}
    )
    assert response.status_code == 200
    assert response.json() == {
        "model": "stub-model",
        "dimension": 3,
        "vectors": [[1.0, 0.0, 0.0], [1.0, 0.0, 0.0]],
    }
    assert stub.calls == [("query", ["عقد", "إيجار"])]


@pytest.mark.parametrize("headers", [{}, {KEY_HEADER: "wrong"}, {KEY_HEADER: KEY + "x"}])
def test_a_missing_or_wrong_key_is_401_and_nothing_is_encoded(
    client: TestClient, stub: StubEncoder, headers: dict[str, str]
) -> None:
    response = client.post("/embed", json={"kind": "passage", "texts": ["x"]}, headers=headers)
    assert response.status_code == 401
    assert stub.calls == []


@pytest.mark.parametrize(
    "body",
    [
        {"kind": "passage", "texts": []},
        {"kind": "passage", "texts": ["x"] * (MAX_TEXTS + 1)},
        {"kind": "passage", "texts": ["x" * (MAX_CHARS + 1)]},
        {"kind": "passage", "texts": [""]},
        {"kind": "other", "texts": ["x"]},
        {"kind": "passage", "texts": ["x"], "model": "other"},
        {"texts": ["x"]},
    ],
)
def test_limits_and_unknown_fields_are_422(
    client: TestClient, stub: StubEncoder, body: dict[str, object]
) -> None:
    assert client.post("/embed", json=body, headers={KEY_HEADER: KEY}).status_code == 422
    assert stub.calls == []


def test_the_limits_themselves_are_accepted(client: TestClient) -> None:
    body = {"kind": "passage", "texts": ["x" * MAX_CHARS] * MAX_TEXTS}
    assert client.post("/embed", json=body, headers={KEY_HEADER: KEY}).status_code == 200


def test_no_text_and_no_key_reach_the_log(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    client.post("/embed", json={"kind": "query", "texts": ["سرّي"]}, headers={KEY_HEADER: KEY})
    logged = " ".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    assert "سرّي" not in logged
    assert KEY not in logged
    (record,) = [r for r in caplog.records if r.getMessage() == "embedded"]
    assert (record.__dict__["kind"], record.__dict__["count"]) == ("query", 1)


def test_a_short_key_is_refused_at_start(stub: StubEncoder) -> None:
    with pytest.raises(ValueError, match="32 characters"):
        create_app(stub, "short")


def test_the_health_answer_names_the_model_only(client: TestClient) -> None:
    assert client.get("/health").json() == {"model": "stub-model", "dimension": 3}
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404
