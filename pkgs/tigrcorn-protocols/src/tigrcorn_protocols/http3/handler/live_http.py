"""HTTP/3 stream delivery independent of the packet processing task."""

import asyncio
from tigrcorn_core.errors import ProtocolError
from tigrcorn_asgi.receive import HTTP2QueuedRequestReceive
from .imports import apply_request_trailer_policy
from .webtransport_stream_flow import (
    _wait_for_outbound_capacity,
    _OUTBOUND_MAX_PENDING_DATAGRAMS,
)


class LiveHTTPMixin:
    async def _feed_http_request(self, session, state, endpoint):
        """Packet processing only publishes data. User code runs outside the lock."""
        sid = state.stream_id
        receive = session.http_inputs.get(sid)
        if receive is None:
            if sid in session.responded_streams:
                state.body_parts.clear()
                return

            async def consumed(size):
                async with session.lock.normal():
                    session.quic.flow.release_input(sid, size)
                    session.quic._maybe_queue_receive_credit(sid)
                    packets = session.quic.take_pending_datagrams()
                    if packets:
                        self._queue_session_outbound_locked(session, packets, endpoint)

            receive = HTTP2QueuedRequestReceive(on_body_consumed=consumed)
            session.http_inputs[sid] = receive
            session.responded_streams.add(sid)
            try:
                task = self._spawn_protocol_task(
                    self._run_http_request(session, state, endpoint),
                    owner=f"http3-stream:{sid}",
                    name=f"tigrcorn-h3-stream-{sid}",
                )
            except RuntimeError:
                if self.metrics is not None:
                    self.metrics.scheduler_task_rejected()
                session.http_inputs.pop(sid, None)
                session.quic.flow.release_input(sid)
                state.body_parts.clear()
                self._queue_session_outbound_locked(
                    session,
                    self._build_http3_response_datagrams_locked(
                        session,
                        sid,
                        503,
                        [(b"content-type", b"text/plain")],
                        b"scheduler overloaded",
                        end_stream=True,
                    ),
                    endpoint,
                )
                return
            session.http_tasks[sid] = task

            def release(done):
                session.http_inputs.pop(sid, None)
                session.http_tasks.pop(sid, None)
                session.quic.flow.release_input(sid)
                if not done.cancelled():
                    done.result()

            task.add_done_callback(release)
        last = len(state.body_parts) - 1 if state.ready else -1
        for index, part in enumerate(state.body_parts):
            session.quic.flow.retain_input(sid, len(part))
            await receive.put_body(part, more_body=index != last)
        state.body_parts.clear()
        if state.ready:
            if state.trailers:
                await receive.put_trailers(
                    apply_request_trailer_policy(
                        state.trailers, self.config.http.trailer_policy
                    )
                )
            await receive.finish_body()

    async def _run_http_request(self, session, state, endpoint):
        sid = state.stream_id
        try:
            packets = await self._invoke_http_app(session, sid, state, endpoint)
            async with session.lock.normal():
                if packets and self.sessions.get(session.addr) is session:
                    self._queue_session_outbound_locked(session, packets, endpoint)
        except Exception:
            async with session.lock.normal():
                if self.sessions.get(session.addr) is session:
                    self._queue_session_outbound_locked(
                        session, [session.quic.reset_stream(sid, 0x102)], endpoint
                    )

    async def _start_http_stream(self, session, stream_id, endpoint, response):
        async with session.lock.normal():
            for status, fields in [
                *response.informational_responses,
                (response.status, response.headers),
            ]:
                packets = self._build_http3_response_datagrams_locked(
                    session, stream_id, status, fields, b"", end_stream=False
                )
                self._queue_session_outbound_locked(session, packets, endpoint)

        async def write(message):
            if message["type"] != "http.response.body":
                raise ProtocolError("expected response body")
            body = message.get("body", b"")
            if isinstance(body, bytes) and 8192 < len(body) <= 65536:
                body = memoryview(body)
            offset = 0
            while True:
                if not await _wait_for_outbound_capacity(
                    self, session, endpoint, max_pending=_OUTBOUND_MAX_PENDING_DATAGRAMS
                ):
                    raise ConnectionError("HTTP/3 session closed")
                async with session.lock.normal():
                    flow = session.quic.flow
                    flow.ensure_stream(stream_id)
                    credit = min(
                        flow.connection_window - flow.connection_bytes_sent,
                        flow.window_for_stream(stream_id)
                        - flow.stream_bytes_sent[stream_id],
                    )
                    size = min(len(body) - offset, 8192, max(credit - 3, 0))
                    if size or offset == len(body):
                        data = body[offset : offset + size]
                        offset += size
                        packets = self._build_http3_data_datagrams_locked(
                            session,
                            stream_id,
                            data,
                            end_stream=offset == len(body)
                            and not message.get("more_body"),
                        )
                        self._queue_session_outbound_locked(session, packets, endpoint)
                        if offset == len(body):
                            return
                await asyncio.sleep(0 if size else 0.001)

        return write
