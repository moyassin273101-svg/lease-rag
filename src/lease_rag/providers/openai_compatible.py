"""``ChatModel`` over one hosted OpenAI-compatible chat endpoint (P-17, ADR-0014).

One adapter for every provider that speaks the OpenAI chat-completions protocol (Gemini's
OpenAI-compatible endpoint, OpenRouter, xAI, later Azure OpenAI). Which provider is used is
configuration only: the base URL, the model name and the key (docs/design/phase7-plan.md
section 3 lists the presets). Nothing provider-specific is hard-coded except one privacy rule:
every OpenRouter request asks for providers that neither collect nor retain the data. It cannot
be switched off.

Security (CLAUDE.md rules 10 and 11, OWASP LLM02/LLM06):

- HTTPS only, certificate and host name verified (the default SSL context). Plain HTTP is
  accepted for a loopback host only (the unit tests' stub server).
- The connection goes to the configured host and nowhere else: no proxy variables are read, no
  redirect is followed, no URL from a user or a passage is ever fetched.
- The key is sent in the ``Authorization`` header and appears nowhere else: not in errors, not in
  logs, not in ``repr``. Errors name the failure class only, never a prompt or an answer.
- Tools (P-19): only the fixed, typed tool schemas of ``lease_rag.chat.tools`` are ever offered.
  The model can only ask for a call; the adapter hands the call back (``ToolCalls``) and never
  runs anything itself.

Streaming: the blocking HTTP stream is read in a worker thread (standard library only, no new
dependency) and handed to the event loop through a queue. Cancelling the iteration shuts the
socket down, also while connecting and after the response took the socket over; the provider
stops generating when its client goes away. A failed request is retried only before the first
token, and only for connection errors, 429 and every 5xx. A stream that ends without ``[DONE]``
or a ``finish_reason`` is a failure, never a complete answer.
"""

import asyncio
import contextlib
import http.client
import json
import random
import ssl
import threading
from collections.abc import AsyncIterator, Callable, Sequence
from typing import Any, Final
from urllib.parse import urlsplit

from lease_rag.ports.llm import (
    ChatModelUnavailable,
    ChatTurn,
    Delta,
    StreamEvent,
    ToolCall,
    ToolCalls,
    Usage,
)

_DONE: Final = object()
_LOOPBACK: Final = frozenset({"127.0.0.1", "::1", "localhost"})
_TOO_MANY: Final = 429
# Wait before retry n (seconds), with up to 25% jitter; Retry-After is honoured up to the cap.
_BACKOFF: Final = (0.5, 1.5)
_RETRY_AFTER_CAP: Final = 5.0
# A rough count when the provider reports no usage: about 3 characters per token for Arabic.
_CHARS_PER_TOKEN: Final = 3
_USER_AGENT: Final = "lease-rag-chat"


class _Retryable(ChatModelUnavailable):
    def __init__(self, reason: str, wait: float | None = None) -> None:
        super().__init__(reason)
        self.wait = wait


def retryable_status(status: int) -> bool:
    """429 and every 5xx are temporary; every other status is final."""
    return status == _TOO_MANY or 500 <= status < 600


class _Socket:
    """The socket of the current attempt, shared by the worker and the cancelling task.

    The lock orders a cancel against the registration: either the worker sees the stop before it
    sends the request (and sends nothing), or the cancel finds the registered socket and shuts it
    down. Shutting down the socket itself, not ``connection.sock``, also ends a ``readline()``
    blocked after ``getresponse()`` took the socket over (``Connection: close``)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sock: Any = None

    def register(self, sock: Any, stop: threading.Event) -> bool:
        """Keep ``sock`` for a cancel; False (and the socket closed) when already stopped."""
        with self._lock:
            if stop.is_set():
                with contextlib.suppress(OSError):
                    sock.close()
                return False
            self._sock = sock
            return True

    def cancel(self, stop: threading.Event) -> None:
        with self._lock:
            stop.set()
            sock = self._sock
        if sock is not None:
            with contextlib.suppress(OSError):
                sock.shutdown(2)


def _call(call: ToolCall) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": call.id,
        "type": "function",
        "function": {"name": call.name, "arguments": call.arguments},
    }
    if call.extra is not None:
        # Gemini: the thought signature must come back with the call (else HTTP 400).
        out["extra_content"] = json.loads(call.extra)
    return out


def _message(turn: ChatTurn) -> dict[str, Any]:
    if turn.role == "tool":
        return {"role": "tool", "tool_call_id": turn.tool_call_id, "content": turn.content}
    message: dict[str, Any] = {"role": turn.role, "content": turn.content}
    if turn.tool_calls:
        message["content"] = turn.content or None
        message["tool_calls"] = [_call(c) for c in turn.tool_calls]
    return message


class OpenAICompatibleLLM:
    def __init__(
        self,
        base_url: str,
        key: str,
        model: str,
        *,
        timeout_seconds: float = 60.0,
        temperature: float = 0.1,
        tools: bool = True,
        retries: int = 2,
    ) -> None:
        parts = urlsplit(base_url)
        host = parts.hostname
        if not host or parts.query or parts.fragment or parts.username or parts.password:
            msg = "the LLM base URL must be https://host[:port][/path]"
            raise ValueError(msg)
        if parts.scheme != "https" and not (parts.scheme == "http" and host in _LOOPBACK):
            msg = "the LLM base URL must use https"
            raise ValueError(msg)
        self._tls = parts.scheme == "https"
        self._host = host
        self._port = parts.port or (443 if self._tls else 80)
        self._path = parts.path.rstrip("/") + "/chat/completions"
        self._key = key
        self._timeout = timeout_seconds
        self._temperature = temperature
        # Per model (LEASE_LLM_TOOLS): a model without tool calling keeps the P-17 path.
        self.supports_tools = tools
        # OpenRouter: every request carries the privacy constraints (ADR-0014). There is no
        # setting that removes them.
        self._privacy = host == "openrouter.ai" or host.endswith(".openrouter.ai")
        self._retries = retries
        self.name = model

    def __repr__(self) -> str:
        return f"OpenAICompatibleLLM(host={self._host!r}, model={self.name!r})"

    def _body(
        self,
        turns: Sequence[ChatTurn],
        max_tokens: int,
        tools: Sequence[dict[str, Any]] | None = None,
    ) -> bytes:
        body: dict[str, Any] = {
            "model": self.name,
            "messages": [_message(t) for t in turns],
            "stream": True,
            "stream_options": {"include_usage": True},
            "max_tokens": max_tokens,
            "temperature": self._temperature,
        }
        if tools:
            body["tools"] = list(tools)
            body["tool_choice"] = "auto"
        if self._privacy:
            # OpenRouter: route only to providers that do not collect (train on) the data and
            # keep zero data retention.
            body["provider"] = {"data_collection": "deny", "zdr": True}
        return json.dumps(body, ensure_ascii=False).encode("utf-8")

    def _connection(self) -> http.client.HTTPConnection:
        if self._tls:
            context = ssl.create_default_context()
            return http.client.HTTPSConnection(
                self._host, self._port, timeout=self._timeout, context=context
            )
        return http.client.HTTPConnection(self._host, self._port, timeout=self._timeout)

    async def stream(
        self,
        turns: Sequence[ChatTurn],
        max_tokens: int,
        tools: Sequence[dict[str, Any]] | None = None,
    ) -> AsyncIterator[StreamEvent]:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[Any] = asyncio.Queue()
        stop = threading.Event()
        socket_ = _Socket()
        body = self._body(turns, max_tokens, tools)
        prompt_chars = sum(len(t.content) for t in turns)

        def put(item: object) -> None:
            loop.call_soon_threadsafe(queue.put_nowait, item)

        def run() -> None:
            try:
                self._attempts(body, socket_, stop, put, prompt_chars)
            except ChatModelUnavailable as error:
                put(ChatModelUnavailable(str(error)))
            except Exception as error:  # reported as a class name only
                put(ChatModelUnavailable(type(error).__name__))
            finally:
                put(_DONE)

        worker = threading.Thread(target=run, name="chat-model", daemon=True)
        worker.start()
        try:
            while True:
                item = await queue.get()
                if item is _DONE:
                    return
                if isinstance(item, ChatModelUnavailable):
                    raise item
                yield item
        finally:
            socket_.cancel(stop)
            await asyncio.to_thread(worker.join, 5)

    def _attempts(
        self,
        body: bytes,
        socket_: _Socket,
        stop: threading.Event,
        put: Callable[[object], None],
        prompt_chars: int,
    ) -> None:
        for attempt in range(self._retries + 1):
            try:
                self._read(body, socket_, stop, put, prompt_chars)
                return
            except _Retryable as error:
                if attempt == self._retries or stop.is_set():
                    raise ChatModelUnavailable(str(error)) from None
                base = _BACKOFF[min(attempt, len(_BACKOFF) - 1)]
                wait = min(error.wait, _RETRY_AFTER_CAP) if error.wait is not None else base
                wait *= 1 + random.uniform(0, 0.25)  # noqa: S311 - jitter, not security
                if stop.wait(wait):
                    return

    def _read(
        self,
        body: bytes,
        socket_: _Socket,
        stop: threading.Event,
        put: Callable[[object], None],
        prompt_chars: int,
    ) -> None:
        connection = self._connection()
        response: http.client.HTTPResponse | None = None
        started = False
        try:
            try:
                # Connect, register the socket, and send only if no cancel came meanwhile.
                connection.connect()
                if not socket_.register(connection.sock, stop):
                    return
                connection.request(
                    "POST",
                    self._path,
                    body=body,
                    headers={
                        "Content-Type": "application/json",
                        "Accept": "text/event-stream",
                        "Authorization": f"Bearer {self._key}",
                        "User-Agent": _USER_AGENT,
                    },
                )
                response = connection.getresponse()
            except ssl.SSLError as error:
                # A certificate or protocol failure is not retried: it will not fix itself.
                raise ChatModelUnavailable(type(error).__name__) from None
            except (OSError, http.client.HTTPException) as error:
                if stop.is_set():
                    return
                raise _Retryable(type(error).__name__) from None
            if response.status != 200:
                response.read()
                reason = f"status {response.status}"
                if retryable_status(response.status):
                    raise _Retryable(reason, _retry_after(response.getheader("Retry-After")))
                raise ChatModelUnavailable(reason)
            usage: Usage | None = None
            calls: dict[int, dict[str, str]] = {}
            slots: dict[int, int] = {}  # the index of a fragment -> its call
            answer_chars = 0
            completed = False  # [DONE] or a finish_reason: the provider ended the answer
            while not stop.is_set():
                try:
                    raw = response.readline()
                except (OSError, http.client.HTTPException) as error:
                    if stop.is_set():
                        return
                    if not started:
                        raise _Retryable(type(error).__name__) from None
                    raise ChatModelUnavailable(type(error).__name__) from None
                if not raw:
                    break
                line = raw.strip()
                if not line.startswith(b"data:"):
                    continue
                data = line[5:].strip()
                if data == b"[DONE]":
                    completed = True
                    break
                text, reported, finished, pieces = _parse(data)
                completed = completed or finished
                for position, piece in pieces:
                    started = True
                    # A fragment with a NEW id at a used index is another call: Gemini sends
                    # parallel calls all at index 0 (P-19 live eval; merging them broke both).
                    slot = slots.get(position)
                    new_id = piece.get("id")
                    if slot is None or (new_id and calls[slot]["id"] not in ("", new_id)):
                        slot = slots[position] = len(calls)
                    call = calls.setdefault(slot, {"id": "", "name": "", "arguments": ""})
                    for key in ("id", "name", "extra"):
                        call[key] = call.get(key) or piece.get(key, "")
                    call["arguments"] += piece.get("arguments", "")
                    # Tool calls are output too: in the estimate when no usage is reported.
                    answer_chars += len(piece.get("arguments", "")) + len(piece.get("name", ""))
                if reported is not None:
                    usage = reported
                if text:
                    started = True
                    answer_chars += len(text)
                    put(Delta(text))
            if stop.is_set():
                return
            if not completed:
                # Cut off, not complete. Retried only while nothing was sent (an empty 200 too).
                if not started:
                    raise _Retryable("incomplete stream")
                raise ChatModelUnavailable("incomplete stream")
            if calls:
                put(
                    ToolCalls(
                        tuple(
                            ToolCall(
                                c["id"] or f"call_{i}",
                                c["name"],
                                c["arguments"],
                                c.get("extra") or None,
                            )
                            for i, c in sorted(calls.items())
                        )
                    )
                )
            put(
                usage
                or Usage(
                    -(-prompt_chars // _CHARS_PER_TOKEN),
                    -(-answer_chars // _CHARS_PER_TOKEN),
                    estimated=True,
                )
            )
        finally:
            # The response holds its own reference to the socket.
            if response is not None:
                response.close()
            connection.close()


def _retry_after(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        seconds = float(value)
    except ValueError:
        return None
    return seconds if seconds >= 0 else None


def _tool_pieces(delta: dict[str, Any]) -> list[tuple[int, dict[str, str]]]:
    """The tool-call fragments of one chunk: (position, id / name / arguments piece)."""
    raw = delta.get("tool_calls")
    if not isinstance(raw, list):
        return []
    pieces = []
    for position, item in enumerate(raw):
        if not isinstance(item, dict):
            continue
        index = item.get("index")
        raw_function = item.get("function")
        function: dict[str, Any] = raw_function if isinstance(raw_function, dict) else {}
        piece = {
            key: value
            for key, value in (
                ("id", item.get("id")),
                ("name", function.get("name")),
                ("arguments", function.get("arguments")),
            )
            if isinstance(value, str)
        }
        if isinstance(item.get("extra_content"), dict):
            piece["extra"] = json.dumps(item["extra_content"], separators=(",", ":"))
        pieces.append((index if isinstance(index, int) else position, piece))
    return pieces


def _parse(data: bytes) -> tuple[str, Usage | None, bool, list[tuple[int, dict[str, str]]]]:
    """The text, the usage, whether the chunk ends the answer (a ``finish_reason``), and the
    tool-call fragments it carries."""
    try:
        chunk = json.loads(data)
    except ValueError:
        raise ChatModelUnavailable("malformed chunk") from None
    if not isinstance(chunk, dict):
        raise ChatModelUnavailable("malformed chunk")
    if "error" in chunk:
        raise ChatModelUnavailable("model error")
    text = ""
    finished = False
    pieces: list[tuple[int, dict[str, str]]] = []
    choices = chunk.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        delta = choices[0].get("delta")
        if isinstance(delta, dict):
            if isinstance(delta.get("content"), str):
                text = delta["content"]
            pieces = _tool_pieces(delta)
        finished = bool(choices[0].get("finish_reason"))
    usage = None
    reported = chunk.get("usage")
    if isinstance(reported, dict):
        prompt, completion = reported.get("prompt_tokens"), reported.get("completion_tokens")
        if isinstance(prompt, int) and isinstance(completion, int):
            usage = Usage(prompt, completion)
    return text, usage, finished, pieces
