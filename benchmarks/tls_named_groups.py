"""Measure both ends of the in-memory handshake, excluding certificate generation."""

from statistics import median
from time import perf_counter_ns, process_time_ns
import tracemalloc
import json
from tigrcorn_security.tls13.handshake import QuicTlsHandshakeDriver as Driver
from tigrcorn_security.tls13.handshake.hybrid import PROFILES, _hybrid_group_available


def trial(mode, group):
    options = dict(transport_mode=mode, named_groups=(group,))
    server = Driver(is_client=False, **options)
    client = Driver(
        is_client=True, trusted_certificates=[server.certificate_pem], **options
    )
    cpu = process_time_ns()
    start = perf_counter_ns()
    request = client.initiate()
    reply = server.receive(request)
    finish = client.receive(reply)
    server.receive(finish)
    elapsed = (perf_counter_ns() - start) / 1e6
    cost = (process_time_ns() - cpu) / 1e6
    assert client.complete and server.complete and client.negotiated_group == group
    return elapsed, cost, len(request) + len(reply) + len(finish)


if __name__ == "__main__":
    for mode in ("stream", "quic"):
        for group in (29, *PROFILES):
            if group != 29 and not _hybrid_group_available(group):
                continue
            trial(mode, group)
            runs = [trial(mode, group) for _ in range(30)]
            tracemalloc.start()
            trial(mode, group)
            peak = tracemalloc.get_traced_memory()[1]
            tracemalloc.stop()
            wall, cpu, wire = zip(*runs)
            print(
                json.dumps(
                    dict(
                        mode=mode,
                        group=group,
                        p50_ms=round(median(wall), 3),
                        p95_ms=round(sorted(wall)[28], 3),
                        mean_cpu_ms=round(sum(cpu) / len(cpu), 3),
                        handshake_bytes=median(wire),
                        python_peak_bytes=peak,
                    )
                )
            )
