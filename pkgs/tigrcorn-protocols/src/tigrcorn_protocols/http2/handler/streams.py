from __future__ import annotations

from .imports import *


class HTTP2StreamsMixin:
    def _release_admission(self, stream_id):
        for leases in (self.stream_admission_leases, self.session_admission_leases):
            lease = leases.pop(stream_id, None)
            if lease is not None:
                lease.release()
        self.admission_refusals.pop(stream_id, None)

    async def _maybe_dispatch(self, stream_id: int) -> None:
        state = self.streams.find(stream_id)
        if state is None or state.dispatched or not state.headers_complete:
            return
        content_length = state.expected_content_length
        if (
            content_length is not None
            and content_length > self.config.max_body_size
            and self._pseudo_headers(state.headers).get(b":method") != b"CONNECT"
        ):
            self._validate_request_headers(state.headers)
            await self._reject_oversized_body(state)
            return
        admission = getattr(self.scheduler, "admission", None)
        if (
            admission is not None
            and self._is_extended_connect_websocket(state.headers)
            and stream_id not in self.session_admission_leases
            and stream_id not in self.admission_refusals
        ):
            from tigrcorn_protocols.scheduler.admission import AdmissionDenied

            try:
                self.session_admission_leases[stream_id] = admission.acquire(
                    "session",
                    source=self.client,
                    connection_id=self.connection_id or str(id(self)),
                )
            except AdmissionDenied as exc:
                self.admission_refusals[stream_id] = exc
        if stream_id in self.admission_refusals:
            await self._write_raw(serialize_rst_stream(stream_id, 0x7))
            self.streams.close(stream_id)
            return
        protocol = self._extended_connect_protocol(state.headers)
        is_ws = self._is_extended_connect_websocket(state.headers)
        is_connect = self._is_generic_connect_tunnel(state.headers)
        if protocol is not None and (
            protocol != b"websocket" or not self.config.websocket.enabled
        ):
            request = self._build_request(state)
            if not self._admit_stream_work(stream_id):
                await self._send_response(
                    stream_id,
                    503,
                    [(b"content-type", b"text/plain")],
                    b"scheduler overloaded",
                )
                self.access_logger.log_http(
                    self.client, request.method, request.path, 503, "HTTP/2"
                )
                self._release_stream_work_lease(stream_id)
                self._cancel_stream(stream_id)
                self.streams.close(stream_id)
                self._maybe_finish_after_goaway()
                return
            state.dispatched = True
            await self._send_response(
                stream_id,
                501,
                [(b"content-type", b"text/plain")],
                b"unsupported extended connect protocol",
            )
            self.access_logger.log_http(
                self.client, request.method, request.path, 501, "HTTP/2"
            )
            self._release_stream_work_lease(stream_id)
            self._cancel_stream(stream_id)
            self.streams.close(stream_id)
            self._maybe_finish_after_goaway()
            return
        if not self._admit_stream_work(stream_id):
            request = self._build_request(state)
            await self._send_response(
                stream_id,
                503,
                [(b"content-type", b"text/plain")],
                b"scheduler overloaded",
            )
            self.access_logger.log_http(
                self.client, request.method, request.path, 503, "HTTP/2"
            )
            self._release_stream_work_lease(stream_id)
            self._cancel_stream(stream_id)
            self.streams.close(stream_id)
            self._maybe_finish_after_goaway()
            return
        state.dispatched = True
        if is_ws:
            await self._start_websocket_stream(stream_id)
            return
        if is_connect:
            await self._start_connect_tunnel(stream_id)
            return
        self.state.last_stream_id = max(self.state.last_stream_id, stream_id)
        request = self._build_request(state)
        self._open_inventory_session(
            stream_id,
            kind="http-request",
            metadata={"method": request.method, "path": request.path},
        )
        task_name = f"tigrcorn-h2-stream-{stream_id}"
        try:
            task = self._spawn_protocol_task(
                self._run_stream(stream_id),
                owner=f"http2-stream:{stream_id}",
                name=task_name,
            )
        except RuntimeError:
            if self.metrics is not None:
                self.metrics.scheduler_task_rejected()
            await self._send_response(
                stream_id,
                503,
                [(b"content-type", b"text/plain")],
                b"scheduler overloaded",
            )
            self.access_logger.log_http(
                self.client, request.method, request.path, 503, "HTTP/2"
            )
            self._close_inventory_session(stream_id, reason="scheduler-overloaded")
            self._release_stream_work_lease(stream_id)
            self._cancel_stream(stream_id)
            self.streams.close(stream_id)
            self._maybe_finish_after_goaway()
            return
        self.stream_tasks[stream_id] = task

    async def _reject_oversized_body(self, state: H2StreamState) -> None:
        stream_id = state.stream_id
        state.request_body_rejected = True
        self._cancel_stream(stream_id)
        if not state.final_response_started:
            await self._send_response(stream_id, 413, [(b"content-length", b"0")], b"")
        if not state.local_closed:
            # A final response is already on the wire and cannot be replaced.
            await self._write_raw(serialize_rst_stream(stream_id, H2_CANCEL))
        elif not state.end_stream_received:
            await self._write_raw(serialize_rst_stream(stream_id, H2_NO_ERROR))
        self._close_inventory_session(stream_id, reason="request-body-too-large")
        self.streams.close(stream_id)
        await self._maybe_replenish_receive_credit(stream_id, state.unconsumed_body_size)
        self._maybe_finish_after_goaway()

    async def _reject_content_length_mismatch(self, state: H2StreamState) -> None:
        stream_id = state.stream_id
        state.request_body_rejected = True
        if state.request_receive is not None:
            await state.request_receive.disconnect()
        await self._write_raw(serialize_rst_stream(stream_id, H2_PROTOCOL_ERROR))
        state.mark_reset_sent()
        self._close_inventory_session(stream_id, reason="content-length-mismatch")
        self._cancel_stream(stream_id)
        self.streams.close(stream_id)
        await self._maybe_replenish_receive_credit(stream_id, state.unconsumed_body_size)
        self._maybe_finish_after_goaway()

    def _release_stream_work_lease(self, stream_id: int) -> None:
        lease = self.stream_work_leases.pop(stream_id, None)
        if lease is not None:
            lease.release()

    def _on_websocket_stream_closed(self, stream_id: int) -> None:
        state = self.streams.find(stream_id)
        if state is not None:
            state.websocket_session = None
        self._release_stream_work_lease(stream_id)
        self._close_inventory_session(stream_id, reason="websocket-complete")
        self._finalize_stream_if_complete(stream_id)

    def _admit_stream_work(self, stream_id: int) -> bool:
        if self.scheduler is None:
            return True
        lease = self.scheduler.acquire_work()
        if lease is None:
            if self.metrics is not None:
                self.metrics.scheduler_task_rejected()
            return False
        self.stream_work_leases[stream_id] = lease
        return True

    def _finalize_stream_if_complete(self, stream_id: int) -> None:
        state = self.streams.find(stream_id)
        if (
            state is None
            or state.websocket_session is not None
            or state.connect_tunnel is not None
        ):
            return
        if state.local_closed and state.end_stream_received:
            self._close_inventory_session(stream_id, reason="stream-complete")
            self._release_stream_work_lease(stream_id)
            self._cancel_stream(stream_id)
            self.streams.close(stream_id)
            self._maybe_finish_after_goaway()

    async def _run_stream(self, stream_id: int) -> None:
        state = self.streams.find(stream_id)
        if state is None:
            self._release_stream_work_lease(stream_id)
            return
        request = self._build_request(state)
        authority = self._pseudo_headers(state.headers).get(b":authority")
        try:
            if self.config.allowed_server_names and not authority_allowed(
                authority, self.config.allowed_server_names
            ):
                await self._send_response(
                    stream_id,
                    421,
                    [(b"content-type", b"text/plain")],
                    b"misdirected request",
                )
                self.access_logger.log_http(
                    self.client, request.method, request.path, 421, "HTTP/2"
                )
                if self.streams.find(stream_id) is not None:
                    self._cancel_stream(stream_id)
                    self.streams.close(stream_id)
                self._maybe_finish_after_goaway()
                return
            if state.end_stream_received:
                result = await self._run_http_app(stream_id, request, allow_push=True, progressive=True)
                if isinstance(result, int):
                    status = result
                else:
                    (
                        status,
                        headers,
                        body,
                        trailers,
                        informational,
                        body_segments,
                        cleanup,
                    ) = result
                    for interim_status, interim_headers in informational:
                        await self._send_stream_headers(
                            stream_id,
                            interim_status,
                            sanitize_early_hints_headers(interim_headers),
                            end_stream=False,
                        )
                    try:
                        await self._send_response(
                            stream_id,
                            status,
                            headers,
                            body,
                            trailers,
                            body_segments=body_segments,
                        )
                    finally:
                        if cleanup is not None:
                            cleanup()
            else:
                status = await self._run_http_app_live(
                    stream_id, request, allow_push=True
                )
            self.access_logger.log_http(
                self.client, request.method, request.path, status, "HTTP/2"
            )
            if self.streams.find(stream_id) is not None:
                self._finalize_stream_if_complete(stream_id)
            self._maybe_finish_after_goaway()
        finally:
            self._close_inventory_session(stream_id, reason="request-complete")
            self._release_stream_work_lease(stream_id)

    def _cancel_stream(self, stream_id: int) -> None:
        self._release_stream_work_lease(stream_id)
        task = self.stream_tasks.pop(stream_id, None)
        if task is not None:
            task.cancel()
        self.waiters.pop(stream_id, None)

    async def _shutdown_streams(self) -> None:
        # Rejections can fail while writing a response before a task exists.
        for stream_id in list(self.stream_work_leases):
            if stream_id not in self.stream_tasks:
                self._release_stream_work_lease(stream_id)
        for stream_id in set(self.stream_admission_leases) | set(self.session_admission_leases):
            self._release_admission(stream_id)
        for state in list(self.streams.streams.values()):
            if state.websocket_session is not None:
                with suppress(Exception):
                    await state.websocket_session.abort()
                self._close_inventory_session(state.stream_id, reason="shutdown")
            if state.connect_tunnel is not None:
                with suppress(Exception):
                    await state.connect_tunnel.abort()
                self._close_inventory_session(state.stream_id, reason="shutdown")
        for stream_id, task in list(self.stream_tasks.items()):
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            self.stream_tasks.pop(stream_id, None)
            self._release_stream_work_lease(stream_id)
            self._close_inventory_session(stream_id, reason="shutdown")
        if not self.state.local_goaway_sent:
            self.state.local_goaway_sent = True
            self.state.local_goaway_last_stream_id = self.state.last_stream_id
            with suppress(Exception):
                await self._write_raw(serialize_goaway(self.state.last_stream_id))
