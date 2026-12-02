from contextlib import ExitStack
import json
import os
from pathlib import Path
import socket
import time

from tigrcorn_config.load import build_config_from_namespace
from tigrcorn_runtime.cli import build_parser
from tigrcorn_runtime.server.supervisor import ServerSupervisor


def _attach_inventory_server(server):
    inventory_app.server = server


def _wait_for(probe, timeout, message):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = probe()
        if result:
            return result
        time.sleep(0.01)
    raise AssertionError(message)


async def inventory_app(scope, receive, send):
    await receive()
    path = scope["path"]
    pid = os.getpid()
    data = {"pid": pid}
    if path.startswith("/hold/"):
        # Park one test worker so subsequent connections reach the other worker.
        barriers = Path(os.environ["TIGRCORN_TEST_WORKER_BARRIERS"])
        name = path.rsplit("/", 1)[1]
        (barriers / f"{name}.ready").write_text(str(pid), encoding="utf-8")
        _wait_for((barriers / f"{name}.release").exists, 20, f"worker {pid} was not released")
    elif path == "/snapshot":
        data["inventory"] = inventory_app.server.connection_inventory()
    body = json.dumps(data).encode("utf-8")
    await send({
        "type": "http.response.start", "status": 200,
        "headers": [(b"content-length", str(len(body)).encode("ascii"))],
    })
    await send({"type": "http.response.body", "body": body})


def _request(sock, path):
    sock.sendall(f"GET {path} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n".encode())


def _response(sock):
    with sock.makefile("rb") as response:
        headers, _, body = response.read().partition(b"\r\n\r\n")
    assert headers.startswith(b"HTTP/1.1 200 "), headers
    return json.loads(body)


def _assert_worker_history(address, pid, expected_paths):
    with socket.create_connection(address, timeout=3) as conn:
        _request(conn, "/snapshot")
        response = _response(conn)
    assert response["pid"] == pid
    snapshot = response["inventory"]
    counts = snapshot["counts"]
    assert counts["active_connections"] == counts["active_sessions"] == 1
    assert counts["connections"] - counts["active_connections"] == 5
    assert counts["sessions"] - counts["active_sessions"] == 3
    assert {
        row["metadata"]["path"] for row in snapshot["sessions"].values() if row["state"] == "closed"
    } == expected_paths


def _fill_worker_history(address, pid, label):
    for index in range(10):
        with socket.create_connection(address, timeout=3) as conn:
            _request(conn, f"/{label}/{index}")
            assert _response(conn)["pid"] == pid
    _assert_worker_history(address, pid, {f"/{label}/{index}" for index in range(7, 10)})


def test_inventory_caps_are_applied_per_worker(tmp_path, monkeypatch):
    monkeypatch.setenv("TIGRCORN_TEST_WORKER_BARRIERS", str(tmp_path))
    config_path = tmp_path / "tigrcorn.toml"
    config_path.write_text(
        "[inventory]\nmax_closed_sessions = 8\nmax_closed_connections = 5\n",
        encoding="utf-8",
    )
    parser = build_parser()
    config = build_config_from_namespace(parser.parse_args([
        f"{__name__}:inventory_app", "--config", str(config_path), "--workers", "2",
        "--host", "127.0.0.1", "--port", "0", "--runtime", "asyncio",
        "--lifespan", "off", "--no-access-log", "--inventory-max-closed-sessions", "3",
    ]))
    config.hooks.on_startup.append(_attach_inventory_server)
    supervisor = ServerSupervisor(app_target=config.app.target, config=config)

    def ready():
        supervisor.poll_workers_once()
        return all(worker.ready for worker in supervisor.workers.workers)

    def read_pid(name):
        path = tmp_path / f"{name}.ready"
        return int(path.read_text(encoding="utf-8") or "0") if path.exists() else None

    try:
        supervisor.start()
        _wait_for(ready, 15, "workers did not become ready")
        address = supervisor.bound_sockets[0].getsockname()
        with ExitStack() as connections:
            first = connections.enter_context(socket.create_connection(address, timeout=3))
            _request(first, "/hold/first")
            first_pid = _wait_for(lambda: read_pid("first"), 5, "first worker did not accept")
            other_pid, = {
                worker.process.pid for worker in supervisor.workers.workers
            } - {first_pid}
            _fill_worker_history(address, other_pid, "other")
            second = connections.enter_context(socket.create_connection(address, timeout=3))
            _request(second, "/hold/second")
            assert _wait_for(lambda: read_pid("second"), 5, "second worker did not accept") == other_pid
            (tmp_path / "first.release").touch()
            assert _response(first)["pid"] == first_pid
            _fill_worker_history(address, first_pid, "first")
            third = connections.enter_context(socket.create_connection(address, timeout=3))
            _request(third, "/hold/third")
            assert _wait_for(lambda: read_pid("third"), 5, "first worker did not park again") == first_pid
            (tmp_path / "second.release").touch()
            assert _response(second)["pid"] == other_pid
            _assert_worker_history(address, other_pid, {"/other/9", "/snapshot", "/hold/second"})
            (tmp_path / "third.release").touch()
            assert _response(third)["pid"] == first_pid
    finally:
        for name in ("first", "second", "third"):
            (tmp_path / f"{name}.release").touch()
        supervisor.stop()
