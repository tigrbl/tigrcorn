from __future__ import annotations

from .imports import *
from .models import *

def _purge_replay_cache(now_ms: int) -> None:
    while _REPLAY_CACHE_EXPIRATIONS and _REPLAY_CACHE_EXPIRATIONS[0][0] <= now_ms:
        expiry, token = heappop(_REPLAY_CACHE_EXPIRATIONS)
        if _REPLAY_CACHE.get(token) == expiry:
            _REPLAY_CACHE.pop(token, None)



def _claim_ticket_for_0rtt(ticket_identity: bytes, *, now_ms: int, ticket_lifetime: int) -> bool:
    token = hashlib.sha256(ticket_identity).digest()
    expiry = now_ms + (ticket_lifetime * 1000)
    with _REPLAY_CACHE_LOCK:
        _purge_replay_cache(now_ms)
        if token in _REPLAY_CACHE:
            return False
        if len(_REPLAY_CACHE) >= _MAX_REPLAY_CACHE_ENTRIES:
            return False
        _REPLAY_CACHE[token] = expiry
        heappush(_REPLAY_CACHE_EXPIRATIONS, (expiry, token))
        return True

__all__ = [name for name in globals() if not name.startswith('__')]
