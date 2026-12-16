from __future__ import annotations

from collections.abc import Awaitable, Callable
import hashlib
import os
import tempfile
from dataclasses import dataclass, field

from tigrcorn_asgi.errors import ASGIProtocolError

from .helpers import format_strong_etag
from .materialize import materialize_response_body_segments
from .segments import BodySegment, FileBodySegment
from .validation import normalize_response_file_segments, normalize_response_pathsend_segment


def _default_spool_threshold() -> int:
    from tigrcorn_asgi import send

    return int(send.DEFAULT_RESPONSE_BODY_SPOOL_THRESHOLD)


@dataclass(slots=True)
class HTTPResponseCollector:
    # Only multi-part responses switch to a live sink. Unary responses keep
    # the existing entity, compression, file, range and correlation machinery.
    start_stream: Callable | None = field(default=None, kw_only=True, repr=False)
    live_send: Callable[[dict], Awaitable[None]] | None = field(default=None, init=False, repr=False)
    expects_trailers: bool = field(default=False, init=False)
    _correlation: bytes | None = field(default=None, init=False, repr=False)

    def bind_tigr_correlation(self, value: bytes) -> bool:
        if self.status is not None or self._correlation is not None:
            return False
        self._correlation = value
        return True

    status: int | None = None
    headers: list[tuple[bytes, bytes]] = field(default_factory=list)
    body_parts: list[bytes] = field(default_factory=list)
    trailers: list[tuple[bytes, bytes]] = field(default_factory=list)
    complete: bool = False
    disconnect_waiter: object | None = field(default=None, init=False, repr=False)
    informational_responses: list[tuple[int, list[tuple[bytes, bytes]]]] = field(default_factory=list)
    body_segments: list[BodySegment] = field(default_factory=list)
    uses_streamed_body: bool = False
    spool_threshold: int = field(default_factory=_default_spool_threshold)
    generate_etag: bool = field(default=True, kw_only=True)
    single_body_limit: int = field(default=0, kw_only=True)
    body_length: int = 0
    _body_digest: object = field(default_factory=lambda: hashlib.blake2s(digest_size=16), repr=False)
    _spool_path: str | None = field(default=None, init=False, repr=False)
    _spool_handle: object | None = field(default=None, init=False, repr=False)
    _body_channel: str | None = field(default=None, init=False, repr=False)

    def _record_body_chunk(self, chunk: bytes) -> None:
        if not chunk:
            return
        self.body_length += len(chunk)
        if self.generate_etag:
            self._body_digest.update(chunk)

    def has_spooled_body(self) -> bool:
        return self._spool_path is not None

    def generated_entity_tag(self) -> bytes | None:
        if not self.generate_etag:
            return None
        if self._body_digest is None:
            self._body_digest = hashlib.blake2s(self.body_parts[0], digest_size=16)
        return format_strong_etag(self._body_digest.hexdigest().encode("ascii"))

    def _ensure_spool_file(self) -> None:
        if self._spool_handle is not None and self._spool_path is not None:
            return
        handle = tempfile.NamedTemporaryFile(prefix="tigrcorn-response-", suffix=".bin", delete=False)
        self._spool_handle = handle
        self._spool_path = handle.name
        if self.body_parts:
            for part in self.body_parts:
                if part:
                    handle.write(part)
            handle.flush()
            self.body_parts.clear()

    def _flush_spool(self) -> None:
        handle = self._spool_handle
        if handle is not None:
            handle.flush()

    def spooled_body_segments(self) -> list[BodySegment]:
        if self._spool_path is None:
            return []
        self._flush_spool()
        return [FileBodySegment(self._spool_path, 0, self.body_length)]

    async def materialize_body(self) -> bytes:
        self.finalize()
        if self._spool_path is None:
            return b"".join(self.body_parts)
        return await materialize_response_body_segments(self.spooled_body_segments())

    def cleanup(self) -> None:
        handle = self._spool_handle
        self._spool_handle = None
        if handle is not None:
            try:
                handle.close()
            except Exception:
                pass
        path = self._spool_path
        self._spool_path = None
        if path:
            try:
                os.unlink(path)
            except FileNotFoundError:
                pass

    async def __call__(self, message: dict) -> None:
        message_type = message["type"]
        if message_type == "http.response.start":
            self._handle_response_start(message)
            return
        if self.live_send is not None:
            if self.complete:
                raise ASGIProtocolError("response already completed")
            if message_type != "http.response.body":
                raise ASGIProtocolError("expected live response body")
            await self.live_send(message)
            self.complete = not (message.get("more_body") or message.get("more_trailers"))
            if self.disconnect_waiter is not None and self.complete:
                self.disconnect_waiter.set()
            return
        if message_type == "http.response.body":
            if (message.get("more_body") and self.start_stream is not None
                    and self.status is not None and not self.complete
                    and self._body_channel is None and not self.expects_trailers
                    and not any(name.lower() == b"trailer" for name, _ in self.headers)):
                self.live_send = await self.start_stream(self)
                await self.live_send(message)
                return
            self._handle_response_body(message)
            return
        if message_type == "tigrcorn.http.response.file":
            self._handle_response_file(message)
            return
        if message_type == "http.response.pathsend":
            self._handle_response_pathsend(message)
            return
        if message_type == "http.response.trailers":
            self._handle_response_trailers(message)
            return
        raise ASGIProtocolError(f"unexpected HTTP send event: {message_type!r}")

    def _handle_response_start(self, message: dict) -> None:
        status = int(message["status"])
        headers = list(message.get("headers", []))
        if self._correlation is not None:
            headers = [(k, v) for k, v in headers if k.lower() != b"x-correlation-id"]
            headers.append((b"x-correlation-id", self._correlation))
        if status < 200:
            if self.status is not None or self.body_parts or self.complete or self.uses_streamed_body or self.has_spooled_body():
                raise ASGIProtocolError("informational response sent after final response start")
            self.informational_responses.append((status, headers))
            return
        if self.status is not None:
            raise ASGIProtocolError("http.response.start sent more than once")
        buffer = message.get("tigr.http.response.buffer", False)
        if type(buffer) is not bool:
            raise ASGIProtocolError("tigr.http.response.buffer must be boolean")
        self.status = status
        if self.generate_etag and any(k.lower() == b"etag" for k, _ in headers):
            self.generate_etag = False
        if buffer:
            self.single_body_limit = 0
            self.start_stream = None
        self.expects_trailers = bool(message.get("trailers"))
        self.headers = headers

    def _handle_response_body(self, message: dict) -> None:
        if self.status is None:
            raise ASGIProtocolError("http.response.body sent before final http.response.start")
        if self._body_channel in {"file", "pathsend"}:
            raise ASGIProtocolError("http.response.body cannot follow streamed file response")
        if self.complete:
            raise ASGIProtocolError("response already completed")
        self._body_channel = "body"
        chunk = message.get("body", b"")
        if isinstance(chunk, memoryview) and (not chunk.c_contiguous or chunk.ndim != 1
                or chunk.format != "B" or not isinstance(chunk.obj, bytes)):
            raise ASGIProtocolError("expected an immutable contiguous byte view")
        chunk = bytes(chunk)
        # A single immutable final body is already materialized. Keep a bounded
        # reference and let normal in-memory response processing calculate the tag.
        if (0 < len(chunk) <= self.single_body_limit and not self.body_parts
                and not self.body_length and not self.expects_trailers
                and not message.get("more_body")):
            self.body_parts.append(chunk)
            self.body_length = len(chunk)
            self._body_digest = None
            self.complete = True
            if self.disconnect_waiter is not None:
                self.disconnect_waiter.set()
            return
        self._record_body_chunk(chunk)
        should_spool = self.has_spooled_body() or (self.spool_threshold > 0 and self.body_length > self.spool_threshold)
        if should_spool:
            self._ensure_spool_file()
            if chunk:
                assert self._spool_handle is not None
                self._spool_handle.write(chunk)
        else:
            self.body_parts.append(chunk)
        self.complete = not self.expects_trailers and not message.get("more_body", False)
        if self.disconnect_waiter is not None and self.complete:
            self.disconnect_waiter.set()

    def _handle_response_file(self, message: dict) -> None:
        if self.status is None:
            raise ASGIProtocolError("tigrcorn.http.response.file sent before final http.response.start")
        if self.body_parts or self.has_spooled_body() or self._body_channel == "body":
            raise ASGIProtocolError("tigrcorn.http.response.file cannot follow buffered body events")
        if self._body_channel == "pathsend":
            raise ASGIProtocolError("tigrcorn.http.response.file cannot follow http.response.pathsend")
        self._body_channel = "file"
        self.uses_streamed_body = True
        self.body_segments.extend(normalize_response_file_segments(message.get("segments")))
        self.complete = not bool(message.get("more_body", False))
        if self.disconnect_waiter is not None and self.complete and not self.expects_trailers:
            self.disconnect_waiter.set()

    def _handle_response_pathsend(self, message: dict) -> None:
        if self.status is None:
            raise ASGIProtocolError("http.response.pathsend sent before final http.response.start")
        if self.body_parts or self.has_spooled_body() or self._body_channel is not None:
            raise ASGIProtocolError("http.response.pathsend cannot be mixed with buffered or streamed body events")
        if bool(message.get("more_body", False)):
            raise ASGIProtocolError("http.response.pathsend does not support more_body")
        self._body_channel = "pathsend"
        self.uses_streamed_body = True
        self.body_segments.append(normalize_response_pathsend_segment(message.get("path")))
        self.complete = True
        if self.disconnect_waiter is not None and self.complete and not self.expects_trailers:
            self.disconnect_waiter.set()

    def _handle_response_trailers(self, message: dict) -> None:
        if self.status is None:
            raise ASGIProtocolError("http.response.trailers sent before final http.response.start")
        self.trailers.extend(list(message.get("trailers", [])))
        self.complete = not bool(message.get("more_trailers", False))
        if self.disconnect_waiter is not None and self.complete:
            self.disconnect_waiter.set()

    def finalize(self) -> None:
        if self.status is None:
            raise ASGIProtocolError("application did not send final http.response.start")
        if not self.complete:
            raise ASGIProtocolError("application returned before completing the response body")
        self._flush_spool()

    def response_tuple(self) -> tuple[int, list[tuple[bytes, bytes]], bytes, list[tuple[bytes, bytes]]]:
        self.finalize()
        assert self.status is not None
        if self._spool_path is None:
            body = b"".join(self.body_parts)
        else:
            with open(self._spool_path, "rb") as handle:
                body = handle.read()
        return self.status, self.headers, body, list(self.trailers)
