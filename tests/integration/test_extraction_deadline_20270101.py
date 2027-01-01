"""A model reply that never finishes must not stall the run."""

import httpx
import pytest

from predoc_pipeline.extract import gemini

pytestmark = pytest.mark.filterwarnings("error")


class _Limiter:
    def acquire(self):
        return "2027-01-01"

    def record(self, **_):
        pass


class _Trickle(httpx.SyncByteStream):
    """Keep-alive bytes forever: each read succeeds, the reply never ends."""

    def __init__(self, clock):
        self.clock = clock
        self.sent = 0

    def __iter__(self):
        while True:
            self.clock[0] += 10.0
            self.sent += 1
            assert self.sent < 1000, "the request was never abandoned"
            yield b" "


def test_endless_keepalive_reply_is_abandoned_as_a_transport_error(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(gemini.time, "monotonic", lambda: clock[0])
    stream = _Trickle(clock)
    transport = httpx.MockTransport(lambda request: httpx.Response(200, stream=stream))
    with httpx.Client(transport=transport) as client:
        extractor = gemini.Extractor(
            api_key="test-key",
            model="test",
            base_url="https://example.org",
            limiter=_Limiter(),
            backend="openrouter",
            timeout=45.0,
            client=client,
        )
        with pytest.raises(gemini.ExtractionError, match="transport error"):
            extractor.extract(text="Research assistant post", source_url="https://example.org/a")

    assert stream.sent <= 20
