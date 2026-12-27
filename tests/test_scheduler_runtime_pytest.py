from __future__ import annotations

import asyncio

import pytest

from tigrcorn.scheduler import ProductionScheduler, SchedulerPolicy
from tigrcorn.protocols.http2.handler import HTTP2ConnectionHandler
from tigrcorn.protocols.http3.handler import HTTP3DatagramHandler


@pytest.mark.asyncio
async def test_connection_leases_and_task_tracking() -> None:
    scheduler = ProductionScheduler(SchedulerPolicy(max_connections=1, max_tasks=2))
    lease = scheduler.acquire_connection()
    assert lease is not None
    assert scheduler.open_connections == 1
    assert scheduler.acquire_connection() is None

    seen: list[int] = []

    async def job(value: int) -> None:
        await asyncio.sleep(0)
        seen.append(value)

    first = scheduler.spawn(job(1), owner="alpha")
    second = scheduler.spawn(job(2), owner="beta")
    await asyncio.gather(first, second)
    assert seen == [1, 2]
    assert scheduler.active_tasks == 0

    lease.release()
    assert scheduler.open_connections == 0
    await scheduler.close()
    assert scheduler.closed


@pytest.mark.asyncio
async def test_scheduler_rejects_spawn_after_close() -> None:
    scheduler = ProductionScheduler(SchedulerPolicy(max_tasks=1))
    await scheduler.close()
    with pytest.raises(RuntimeError, match="scheduler is closed"):
        scheduler.spawn(asyncio.sleep(0))


@pytest.mark.asyncio
async def test_spawn_tracked_enforces_task_quota_without_double_admission() -> None:
    scheduler = ProductionScheduler(
        SchedulerPolicy(max_tasks=1, limit_concurrency=1)
    )
    lease = scheduler.acquire_work()
    assert lease is not None
    release = asyncio.Event()

    async def admitted_job() -> None:
        await release.wait()

    task = scheduler.spawn_tracked(admitted_job(), owner="http-stream")
    assert scheduler.active_tasks == 1
    assert scheduler.current_inflight == 1
    with pytest.raises(RuntimeError, match="task quota exceeded"):
        scheduler.spawn_tracked(asyncio.sleep(0), owner="second-stream")

    release.set()
    await task
    assert scheduler.active_tasks == 0
    assert scheduler.current_inflight == 1
    lease.release()
    assert scheduler.current_inflight == 0


@pytest.mark.asyncio
async def test_http2_and_http3_helpers_share_scheduler_task_quota() -> None:
    scheduler = ProductionScheduler(SchedulerPolicy(max_tasks=1))
    http2 = object.__new__(HTTP2ConnectionHandler)
    http2.scheduler = scheduler
    http3 = object.__new__(HTTP3DatagramHandler)
    http3.scheduler = scheduler
    release = asyncio.Event()

    async def request_task() -> None:
        await release.wait()

    task = http2._spawn_protocol_task(
        request_task(), owner="http2-stream:1", name="http2-request"
    )
    with pytest.raises(RuntimeError, match="task quota exceeded"):
        http3._spawn_protocol_task(
            asyncio.sleep(0), owner="http3-stream:1", name="http3-request"
        )

    release.set()
    await task
    assert scheduler.active_tasks == 0
