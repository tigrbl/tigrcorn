"""Contract events for stream lifecycle and resume negotiation."""

from typing import Literal


def stream_control(session_id: str, stream_id: str, action: Literal["close", "reset", "stop_sending"]) -> dict:
    if action not in ("close", "reset", "stop_sending"):
        raise ValueError("invalid stream action")
    return {"type": f"webtransport.stream.{action}", "session_id": session_id, "stream_id": stream_id}


def resume_event(action: Literal["request", "accept", "reject"], *, resume_token: str,
                 client_id: str, session_id: str, stream_id: str, binding: str,
                 accepted_offset: int | None = None, reason: str | None = None) -> dict:
    event = dict(type=f"stream.resume.{action}", resume_token=resume_token, client_id=client_id,
                 session_id=session_id, stream_id=stream_id, binding=binding)
    if action == "accept" and type(accepted_offset) is int and accepted_offset >= 0 and reason is None:
        return {**event, "accepted_offset": accepted_offset}
    if action == "reject" and reason and accepted_offset is None:
        return {**event, "reason": reason}
    if action == "request" and reason is None and accepted_offset is None:
        return event
    raise ValueError("invalid resume action or parameters")
