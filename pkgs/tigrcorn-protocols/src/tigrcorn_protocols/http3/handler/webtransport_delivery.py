from __future__ import annotations


import asyncio
import logging

logger = logging.getLogger("tigrcorn")
WEBTRANSPORT_ASGI_CHUNK_SIZE = 16 * 1024
WEBTRANSPORT_ASGI_MAX_DELAY_MS = 5


class _HTTP3WebTransportSessionDelivery:
    async def _feed_client_stream_data(
        self,
        stream_id: str,
        data: bytes,
        *,
        end_stream: bool,
        framing: str | None,
    ) -> None:
        buffer = self.client_stream_buffers.setdefault(stream_id, bytearray())
        self.client_stream_framings[stream_id] = framing
        buffer.extend(data)
        chunk_size = self._client_stream_coalesce_bytes()
        while len(buffer) >= chunk_size:
            chunk = bytes(buffer[:chunk_size])
            del buffer[:chunk_size]
            final_chunk = end_stream and not buffer
            self._trace_client_stream_flush(stream_id, chunk, reason="size")
            await self._put_stream_event(
                stream_id,
                chunk,
                end_stream=final_chunk,
                stream_direction="client_to_server",
                framing=framing,
            )
        if end_stream:
            self._cancel_client_stream_flush(stream_id)
            if buffer or not data:
                self._trace_client_stream_flush(stream_id, bytes(buffer), reason="fin")
                await self._put_stream_event(
                    stream_id,
                    bytes(buffer),
                    end_stream=True,
                    stream_direction="client_to_server",
                    framing=framing,
                )
            self.client_stream_buffers.pop(stream_id, None)
            self.client_stream_framings.pop(stream_id, None)
        elif buffer:
            self._schedule_client_stream_flush(stream_id)
        else:
            self._cancel_client_stream_flush(stream_id)

    def _client_stream_coalesce_bytes(self) -> int:
        config = getattr(getattr(self.handler, "config", None), "webtransport", None)
        configured = getattr(config, "stream_receive_coalesce_bytes", None)
        return max(1, int(configured or WEBTRANSPORT_ASGI_CHUNK_SIZE))

    def _client_stream_max_delay_ms(self) -> int:
        config = getattr(getattr(self.handler, "config", None), "webtransport", None)
        configured = getattr(config, "stream_receive_max_delay_ms", None)
        return max(
            0,
            int(WEBTRANSPORT_ASGI_MAX_DELAY_MS if configured is None else configured),
        )

    def _schedule_client_stream_flush(self, stream_id: str) -> None:
        if stream_id in self.client_stream_flush_tasks:
            return
        delay_ms = self._client_stream_max_delay_ms()
        try:
            self.client_stream_flush_tasks[stream_id] = (
                self._spawn_task(
                    self._flush_client_stream_after_delay(stream_id, delay_ms),
                    owner=f"webtransport-flush:{self.session_id}:{stream_id}",
                    name=f"tigrcorn-webtransport-flush-{self.session_id}-{stream_id}",
                )
            )
        except RuntimeError:
            metrics = getattr(self.handler, "metrics", None)
            if metrics is not None:
                metrics.scheduler_task_rejected()

    async def _flush_client_stream_after_delay(
        self, stream_id: str, delay_ms: int
    ) -> None:
        try:
            if delay_ms:
                await asyncio.sleep(delay_ms / 1000)
            if self.closed:
                return
            buffer = self.client_stream_buffers.get(stream_id)
            if not buffer:
                return
            chunk = bytes(buffer)
            buffer.clear()
            self._trace_client_stream_flush(stream_id, chunk, reason="deadline")
            await self._put_stream_event(
                stream_id,
                chunk,
                end_stream=False,
                stream_direction="client_to_server",
                framing=self.client_stream_framings.get(stream_id),
            )
        finally:
            self.client_stream_flush_tasks.pop(stream_id, None)

    def _cancel_client_stream_flush(self, stream_id: str) -> None:
        task = self.client_stream_flush_tasks.pop(stream_id, None)
        if task is not None and task is not asyncio.current_task():
            task.cancel()

    def _trace_client_stream_flush(
        self, stream_id: str, data: bytes, *, reason: str
    ) -> None:
        self._trace_webtransport(
            "webtransport.stream.buffer.flush",
            **self._trace_session_fields(),
            stream_id=stream_id,
            session_id=self.session_id,
            bytes=len(data),
            reason=reason,
        )

    async def _put_stream_event(
        self,
        stream_id: str,
        data: bytes,
        *,
        end_stream: bool,
        stream_direction: str,
        framing: str | None,
    ) -> None:
        # QUIC may deliver FIN in a zero-length STREAM frame after the final
        # data frame. Surface that terminal event so applications can finish
        # buffering a message previously delivered with `more=True`.
        if data or end_stream:
            event = {
                "type": "webtransport.stream.receive",
                "session_id": self.session_id,
                "stream_id": stream_id,
                "stream_direction": stream_direction,
                "data": data,
                "more": not end_stream,
            }
            if framing is not None:
                event["framing"] = framing
            self._trace_webtransport(
                "webtransport.asgi.receive",
                **self._trace_session_fields(),
                stream_id=stream_id,
                session_id=self.session_id,
                owner_stream_id=self.stream_id,
                type="webtransport.stream.receive",
                stream_direction=stream_direction,
                bytes=len(data),
                fin=bool(end_stream),
            )
            await self.receive.put(event)
