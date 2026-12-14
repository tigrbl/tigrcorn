
import pytest

from tigrcorn_config.defaults import default_config
from tigrcorn_protocols.scheduler.admission import AdmissionDenied

@pytest.mark.parametrize("shared", [False, True])
def test_runner_admission_storage_and_limits(tmp_path, shared):
    from tigrcorn.server.runner import TigrCornServer

    config = default_config()
    config.admission.max_active_streams_per_instance = 1
    if shared:
        config.admission.coordinator_path = str(tmp_path / "shared.db")

    async def app(scope, receive, send):
        pass

    controllers = [
        TigrCornServer(app, config).scheduler.admission for _ in range(2)
    ]
    first, second = controllers
    try:
        expected = config.admission.coordinator_path if shared else ":memory:"
        assert first.path == second.path == expected
        lease = first.acquire("stream", source="a")
        with pytest.raises(AdmissionDenied):
            first.acquire("stream", source="b")
        if shared:
            with pytest.raises(AdmissionDenied):
                second.acquire("stream", source="c")
        else:
            second.acquire("stream", source="c").release()
        lease.release()
        second.acquire("stream", source="c").release()
    finally:
        for controller in controllers:
            controller.close()
