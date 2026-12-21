"""P-17 OpenAICompatibleLLM against a stub of an OpenAI-compatible streaming endpoint.

The stub listens on 127.0.0.1 only: no test makes a network call outside this machine."""

import asyncio
import contextlib
import http.client
import json
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, ClassVar

import pytest

from lease_rag.ports.llm import (
    ChatModel,
    ChatModelUnavailable,
    ChatTurn,
    Delta,
    ToolCall,
    ToolCalls,
    Usage,
)
from lease_rag.providers import openai_compatible
from lease_rag.providers.openai_compatible import OpenAICompatibleLLM

KEY = "test-key-not-a-secret"


def chunk(payload: dict[str, Any]) -> bytes:
    return b"data: " + json.dumps(payload, ensure_ascii=False).encode() + b"\n\n"


def delta(text: str) -> bytes:
    return chunk({"choices": [{"delta": {"content": text}}]})


DONE = b"data: [DONE]\n\n"


class Stub(BaseHTTPRequestHandler):
    # One plan per request, in order: {"status": int, "lines": [...], "headers": {...}} or
    # {"slow": True} for an endless stream, or {"drop_after": [...]} to cut the stream.
    plans: ClassVar[list[dict[str, Any]]] = []
    seen: ClassVar[list[dict[str, Any]]] = []
    stopped: ClassVar[threading.Event] = threading.Event()

    def log_message(self, *_args: object) -> None:
        return

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Stub.seen.append({"path": self.path, "auth": self.headers["Authorization"], "body": body})
        plan = Stub.plans.pop(0) if Stub.plans else {"status": 500}
        status = plan.get("status", 200)
        self.send_response(status)
        for name, value in plan.get("headers", {}).items():
            self.send_header(name, value)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        if status != 200:
            self.wfile.write(b'{"error": {"message": "x"}}')
            return
        if "stall" in plan:
            # Some text, then silence until the client goes away (HTTP/1.0: the response owns
            # the socket on the client side, like Connection: close).
            for line in plan["stall"]:
                self.wfile.write(line)
            self.wfile.flush()
            with contextlib.suppress(OSError):
                self.rfile.read(1)
            Stub.stopped.set()
            return
        if plan.get("slow"):
            try:
                while True:
                    self.wfile.write(delta("ك"))
                    self.wfile.flush()
                    threading.Event().wait(0.02)
            except OSError:
                Stub.stopped.set()
            return
        for line in plan.get("lines", plan.get("drop_after", [])):
            self.wfile.write(line)
        self.wfile.flush()
        if "drop_after" in plan:
            self.close_connection = True
            self.connection.shutdown(2)


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    Stub.plans, Stub.seen = [], []
    Stub.stopped.clear()
    monkeypatch.setattr(openai_compatible, "_BACKOFF", (0.01, 0.01))
    monkeypatch.setattr(openai_compatible, "_RETRY_AFTER_CAP", 0.05)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}/v1"
    httpd.shutdown()
    httpd.server_close()


def model(url: str, **options: Any) -> OpenAICompatibleLLM:
    return OpenAICompatibleLLM(url, KEY, "test-model", timeout_seconds=5, **options)


async def collect(llm: OpenAICompatibleLLM) -> list[object]:
    return [e async for e in llm.stream([ChatTurn("user", "سؤال")], 50)]


def test_it_is_a_chat_model() -> None:
    assert isinstance(model("https://llm.example.test/v1"), ChatModel)


@pytest.mark.parametrize(
    "url",
    [
        "http://llm.example.test/v1",  # plain HTTP to a remote host
        "ftp://llm.example.test",
        "https://user:pw@llm.example.test/v1",
        "https://llm.example.test/v1?key=x",
        "https://",
    ],
)
def test_only_https_to_a_plain_host_is_accepted(url: str) -> None:
    with pytest.raises(ValueError, match="base URL"):
        model(url)


def test_the_key_is_not_in_the_repr() -> None:
    assert KEY not in repr(model("https://llm.example.test/v1"))


def test_deltas_then_the_reported_usage(server: str) -> None:
    Stub.plans = [
        {
            "lines": [
                b": keep-alive\n\n",
                delta("الإيجار "),
                delta("48,000 [1]"),
                chunk({"choices": [], "usage": {"prompt_tokens": 120, "completion_tokens": 7}}),
                DONE,
            ]
        }
    ]
    events = asyncio.run(collect(model(server)))
    assert events == [Delta("الإيجار "), Delta("48,000 [1]"), Usage(120, 7)]
    request = Stub.seen[0]
    assert request["path"] == "/v1/chat/completions"
    assert request["auth"] == f"Bearer {KEY}"
    body = request["body"]
    assert body["model"] == "test-model"
    assert body["stream"] is True and body["stream_options"] == {"include_usage": True}
    assert body["max_tokens"] == 50
    assert set(body) == {
        "model",
        "messages",
        "stream",
        "stream_options",
        "max_tokens",
        "temperature",
    }


def test_openrouter_requests_ask_for_no_data_collection_and_zero_retention() -> None:
    turns = [ChatTurn("user", "q")]
    on = json.loads(model("https://openrouter.ai/api/v1")._body(turns, 10))
    assert on["provider"] == {"data_collection": "deny", "zdr": True}
    sub = json.loads(model("https://eu.openrouter.ai/api/v1")._body(turns, 10))
    assert sub["provider"] == {"data_collection": "deny", "zdr": True}
    other = json.loads(model("https://api.x.ai/v1")._body(turns, 10))
    assert "provider" not in other


def test_usage_is_estimated_when_the_provider_reports_none(server: str) -> None:
    Stub.plans = [{"lines": [delta("abcdef"), DONE]}]
    events = asyncio.run(collect(model(server)))
    assert events[-1] == Usage(2, 2, estimated=True)


def test_a_temporary_failure_is_retried_before_the_first_token(server: str) -> None:
    Stub.plans = [
        {"status": 503},
        {"status": 429, "headers": {"Retry-After": "30"}},  # capped, not 30 s
        {"lines": [delta("نعم [1]"), DONE]},
    ]
    events = asyncio.run(collect(model(server)))
    assert events[0] == Delta("نعم [1]")
    assert len(Stub.seen) == 3


def test_retries_stop_after_the_limit(server: str) -> None:
    Stub.plans = [{"status": 503}] * 3
    with pytest.raises(ChatModelUnavailable, match="status 503"):
        asyncio.run(collect(model(server)))
    assert len(Stub.seen) == 3  # one try and two retries


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_a_client_error_is_not_retried(server: str, status: int) -> None:
    Stub.plans = [{"status": status}]
    with pytest.raises(ChatModelUnavailable, match=f"status {status}") as error:
        asyncio.run(collect(model(server)))
    assert len(Stub.seen) == 1
    assert KEY not in str(error.value) and "سؤال" not in str(error.value)


def test_nothing_is_retried_once_text_has_been_streamed(server: str) -> None:
    Stub.plans = [{"drop_after": [delta("جزء")]}, {"lines": [delta("مرة ثانية"), DONE]}]
    events: list[object] = []

    async def run() -> None:
        async for event in model(server).stream([ChatTurn("user", "q")], 50):
            events.append(event)

    # The stream ends without [DONE] or a finish_reason: the text so far, then a failure, never
    # a normal end (CodeRabbit #29).
    with pytest.raises(ChatModelUnavailable, match="incomplete stream"):
        asyncio.run(run())
    assert events == [Delta("جزء")]
    assert len(Stub.seen) == 1


def test_an_empty_answer_is_retried_then_unavailable(server: str) -> None:
    Stub.plans = [{"lines": []}] * 3  # 200, then the connection ends: nothing, no [DONE]
    with pytest.raises(ChatModelUnavailable, match="incomplete stream"):
        asyncio.run(collect(model(server)))
    assert len(Stub.seen) == 3


def test_a_finish_reason_ends_the_answer_without_done(server: str) -> None:
    Stub.plans = [
        {"lines": [delta("نعم [1]"), chunk({"choices": [{"delta": {}, "finish_reason": "stop"}]})]}
    ]
    events = asyncio.run(collect(model(server)))
    assert events[0] == Delta("نعم [1]")
    assert isinstance(events[-1], Usage)


@pytest.mark.parametrize("status", [500, 501, 529, 599])
def test_every_5xx_is_retried(server: str, status: int) -> None:
    Stub.plans = [{"status": status}, {"lines": [delta("نعم [1]"), DONE]}]
    assert asyncio.run(collect(model(server)))[0] == Delta("نعم [1]")
    assert len(Stub.seen) == 2


@pytest.mark.parametrize(
    ("lines", "reason"),
    [
        ([b"data: not json\n\n"], "malformed chunk"),
        ([chunk({"error": {"message": "boom"}})], "model error"),
    ],
)
def test_a_bad_stream_names_the_class_only(server: str, lines: list[bytes], reason: str) -> None:
    Stub.plans = [{"lines": lines}]
    with pytest.raises(ChatModelUnavailable, match=reason):
        asyncio.run(collect(model(server)))


def test_an_unreachable_endpoint_is_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(openai_compatible, "_BACKOFF", (0.01, 0.01))
    with pytest.raises(ChatModelUnavailable):
        asyncio.run(collect(model("http://127.0.0.1:9/v1")))


def test_cancelling_the_stream_closes_the_connection(server: str) -> None:
    Stub.plans = [{"slow": True}]

    async def take_three() -> int:
        stream = model(server).stream([ChatTurn("user", "q")], 50)
        count = 0
        async for _ in stream:
            count += 1
            if count == 3:
                break
        await stream.aclose()  # type: ignore[attr-defined]
        return count

    assert asyncio.run(take_three()) == 3
    assert Stub.stopped.wait(5), "the server kept writing after the client went away"
    assert len(Stub.seen) == 1


def test_cancelling_a_stalled_stream_ends_the_read_with_connection_close(server: str) -> None:
    """readline() blocked on a silent provider ends when the answer is cancelled, although
    getresponse() detached the socket from the connection (CodeRabbit #29)."""
    Stub.plans = [{"stall": [delta("أول")]}]

    async def first_then_cancel() -> float:
        stream = model(server).stream([ChatTurn("user", "q")], 50)
        assert await anext(stream) == Delta("أول")  # type: ignore[call-overload]
        started = time.monotonic()
        await stream.aclose()  # type: ignore[attr-defined]
        return time.monotonic() - started

    assert asyncio.run(first_then_cancel()) < 2
    assert Stub.stopped.wait(5)


def test_a_cancel_while_connecting_sends_no_request(
    server: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ordered by events, not by timing (CodeRabbit CLI review of #29): the cancel is issued
    while connect() is held, and connect() completes only after it."""
    connect = http.client.HTTPConnection.connect
    entered, release = threading.Event(), threading.Event()

    def held_connect(self: http.client.HTTPConnection) -> None:
        entered.set()
        release.wait(5)
        connect(self)

    monkeypatch.setattr(http.client.HTTPConnection, "connect", held_connect)
    Stub.plans = [{"lines": [delta("نعم [1]"), DONE]}]

    async def cancel_while_connecting() -> None:
        task = asyncio.ensure_future(collect(model(server)))
        assert await asyncio.to_thread(entered.wait, 5)
        task.cancel()
        await asyncio.sleep(0)  # the cancel reaches the stream's cleanup, which sets the stop
        release.set()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    asyncio.run(cancel_while_connecting())
    time.sleep(0.2)
    assert Stub.seen == []


# ------------------------------------------------------------------ P-19 tool calls
def _tool_delta(index: int, **fields: Any) -> bytes:
    function = {k: v for k, v in fields.items() if k in ("name", "arguments")}
    call: dict[str, Any] = {"index": index, "function": function}
    if "id" in fields:
        call["id"] = fields["id"]
    return chunk({"choices": [{"delta": {"tool_calls": [call]}}]})


def test_tool_calls_are_assembled_from_fragments(server: str) -> None:
    Stub.plans = [
        {
            "lines": [
                _tool_delta(0, id="call_a", name="count_contracts", arguments='{"filt'),
                _tool_delta(1, id="call_b", name="search_passages", arguments='{"query":'),
                _tool_delta(0, arguments='ers":{}}'),
                _tool_delta(1, arguments='"تأمين"}'),
                chunk({"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}),
                chunk({"choices": [], "usage": {"prompt_tokens": 50, "completion_tokens": 9}}),
                DONE,
            ]
        }
    ]
    tools = [{"type": "function", "function": {"name": "count_contracts", "parameters": {}}}]
    llm = model(server)
    assert llm.supports_tools is True

    async def run() -> list[object]:
        return [e async for e in llm.stream([ChatTurn("user", "كم؟")], 50, tools=tools)]

    events = asyncio.run(run())
    assert events == [
        ToolCalls(
            (
                ToolCall("call_a", "count_contracts", '{"filters":{}}'),
                ToolCall("call_b", "search_passages", '{"query":"تأمين"}'),
            )
        ),
        Usage(50, 9),
    ]
    body = Stub.seen[0]["body"]
    assert body["tools"] == tools
    assert body["tool_choice"] == "auto"


def test_tool_turns_are_sent_in_the_openai_shape() -> None:
    call = ToolCall("call_a", "count_contracts", "{}")
    turns = [
        ChatTurn("user", "كم؟"),
        ChatTurn("assistant", "", tool_calls=(call,)),
        ChatTurn("tool", "نتيجة", tool_call_id="call_a"),
    ]
    body = json.loads(model("https://llm.example.test/v1")._body(turns, 10))
    assert "tools" not in body
    assert body["messages"][1] == {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": "call_a",
                "type": "function",
                "function": {"name": "count_contracts", "arguments": "{}"},
            }
        ],
    }
    assert body["messages"][2] == {"role": "tool", "tool_call_id": "call_a", "content": "نتيجة"}


def test_provider_extra_content_of_a_call_goes_back_unchanged(server: str) -> None:
    extra = {"google": {"thought_signature": "c2lnbmF0dXJl"}}
    call = {"index": 0, "id": "call_a", "function": {"name": "count_contracts", "arguments": "{}"}}
    Stub.plans = [
        {
            "lines": [
                chunk({"choices": [{"delta": {"tool_calls": [{**call, "extra_content": extra}]}}]}),
                chunk({"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}),
                DONE,
            ]
        }
    ]
    llm = model(server)

    async def run() -> list[object]:
        return [e async for e in llm.stream([ChatTurn("user", "x")], 50, tools=[])]

    (calls, _usage) = asyncio.run(run())
    assert isinstance(calls, ToolCalls)
    turn = ChatTurn("assistant", "", tool_calls=calls.calls)
    body = json.loads(llm._body([turn], 10))
    assert body["messages"][0]["tool_calls"][0]["extra_content"] == extra


def test_parallel_calls_at_the_same_index_stay_separate(server: str) -> None:
    Stub.plans = [
        {
            "lines": [
                _tool_delta(
                    0, id="a", name="count_contracts", arguments='{"filters":{"city":"x"}}'
                ),
                _tool_delta(
                    0, id="b", name="count_contracts", arguments='{"filters":{"city":"y"}}'
                ),
                chunk({"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}),
                DONE,
            ]
        }
    ]
    llm = model(server)

    async def run() -> list[object]:
        return [e async for e in llm.stream([ChatTurn("user", "x")], 50, tools=[])]

    calls = asyncio.run(run())[0]
    assert calls == ToolCalls(
        (
            ToolCall("a", "count_contracts", '{"filters":{"city":"x"}}'),
            ToolCall("b", "count_contracts", '{"filters":{"city":"y"}}'),
        )
    )
