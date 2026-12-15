from __future__ import annotations

from heapq import heapify, heappop, heappush
from dataclasses import dataclass, field

_PACKET_THRESHOLD = 3
_TIME_THRESHOLD = 9 / 8
_GRANULARITY = 0.001
_PERSISTENT_CONGESTION_THRESHOLD = 3


@dataclass(slots=True)
class PacketRecord:
    packet_number: int
    sent_time: float
    bytes_sent: int
    ack_eliciting: bool = True
    in_flight: bool = True
    packet_space: str = 'application'
    is_pto_probe: bool = False
    controller_notified: bool = False


@dataclass(slots=True)
class LossSpace:
    name: str
    outstanding: dict[int, PacketRecord] = field(default_factory=dict)
    largest_acked: int = -1
    largest_sent: int = -1
    loss_time: float | None = None
    _pto: list[tuple[float, int]] = field(default_factory=list, init=False, repr=False, compare=False)

    def track_pto(self, record: PacketRecord) -> None:
        # Defer removal to the next query. Bound stale entries even when a
        # packet is repeatedly queued and reactivated without an ACK.
        if len(self._pto) > 2 * len(self.outstanding) + 32:
            self._rebuild_pto()
        else:
            heappush(self._pto, (record.sent_time, record.packet_number))

    def _rebuild_pto(self) -> None:
        self._pto = [(p.sent_time, p.packet_number) for p in self.outstanding.values()
                     if p.ack_eliciting and p.in_flight]
        heapify(self._pto)

    def oldest_in_flight(self) -> float | None:
        if len(self._pto) > 2 * len(self.outstanding) + 32:
            self._rebuild_pto()
        while self._pto:
            timestamp, number = self._pto[0]
            record = self.outstanding.get(number)
            if record is not None and record.in_flight and record.ack_eliciting and record.sent_time == timestamp:
                return timestamp
            heappop(self._pto)
            if not self._pto and record is not None and record.in_flight and record.ack_eliciting:
                # Recovery clocks can retime a packet in place.
                self._rebuild_pto()
        return None


@dataclass(slots=True)
class RttStats:
    latest_rtt: float = 0.0
    min_rtt: float = 0.0
    smoothed_rtt: float = 0.0
    rttvar: float = 0.0
    max_ack_delay: float = 0.025
    initialized: bool = False


@dataclass(slots=True)
class RecoverySnapshot:
    bytes_in_flight: int
    congestion_window: int
    ssthresh: int
    smoothed_rtt: float
    rttvar: float
    latest_rtt: float
    pto_count: int
    outstanding_packets: int
    pacing_rate: float
    pacing_budget: float
    persistent_congestion: bool
    earliest_loss_time: float | None

