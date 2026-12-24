import logging

from agentproxy import flowlog, repeats
from agentproxy.repeats import FIRST_SUMMARY_SECONDS, MAX_KEYS, NEXT_SUMMARY_SECONDS, ProxyNoise, Repeats

CLIENT_LINE = "Client TLS handshake failed. The client does not trust the proxy's certificate for pinned.example.com"
SERVER_LINE = "Server TLS handshake failed. Certificate verify failed: unable to get local issuer certificate"


class Clock:
    def __init__(self):
        self.now = 1_700_000_000.0

    def __call__(self):
        return self.now


class TlsRecord:
    def __init__(self, host="pinned.example.com", error="does not trust"):
        self.host = host
        self.error = error


def test_only_the_first_repeat_passes_and_the_rest_are_counted():
    clock = Clock()
    seen = Repeats(clock)
    assert seen.is_first("a") and not seen.is_first("a")
    clock.now += 5
    assert not seen.is_first("a") and seen.is_first("b")
    assert seen.summaries() == []
    clock.now += FIRST_SUMMARY_SECONDS
    assert seen.summaries() == [("a", 2, 1_700_000_000.0, 1_700_000_005.0)]
    assert seen.summaries() == []


def test_next_summary_waits_longer_and_starts_from_its_own_first_repeat():
    clock = Clock()
    seen = Repeats(clock)
    seen.is_first("a")
    seen.is_first("a")
    clock.now += FIRST_SUMMARY_SECONDS
    seen.summaries()
    clock.now += 100
    second_start = clock.now
    seen.is_first("a")
    clock.now += FIRST_SUMMARY_SECONDS
    assert seen.summaries() == []
    clock.now += NEXT_SUMMARY_SECONDS
    assert seen.summaries() == [("a", 1, second_start, second_start)]


def test_stopping_engine_gets_every_unreported_repeat():
    seen = Repeats(Clock())
    seen.is_first("a")
    seen.is_first("a")
    assert [item[:2] for item in seen.summaries(everything=True)] == [("a", 1)]


def test_forgotten_key_still_reports_its_repeats():
    seen = Repeats(Clock())
    seen.is_first("old")
    seen.is_first("old")
    for index in range(MAX_KEYS):
        seen.is_first(index)
    assert [item[:2] for item in seen.summaries()] == [("old", 1)]
    assert seen.is_first("old")


def test_tls_refusals_of_one_host_give_one_line_and_a_summary(caplog):
    flow_log = flowlog.FlowLog()
    with caplog.at_level(logging.WARNING, logger="agentproxy.flows"):
        for seq in range(1, 31):
            flow_log.tls_failed(TlsRecord(), seq)
        flow_log.tls_failed(TlsRecord("other.example.com"), 31)
        flow_log.flush(everything=True)
    lines = [record.getMessage() for record in caplog.records]
    assert lines[:2] == ["tls #1 CONNECT pinned.example.com: does not trust",
                         "tls #31 CONNECT other.example.com: does not trust"]
    assert len(lines) == 3 and lines[2].startswith("tls CONNECT pinned.example.com: does not trust: 29 more like this from ")


def test_tls_without_connect_is_named_once(caplog):
    flow_log = flowlog.FlowLog()
    with caplog.at_level(logging.WARNING, logger="agentproxy.flows"):
        flow_log.tls_without_connect()
        flow_log.tls_without_connect()
    assert [record.getMessage() for record in caplog.records] == [flowlog.DIRECT_TLS]


def test_proxy_noise_drops_duplicates_of_our_own_lines(caplog):
    noise = ProxyNoise()
    logger = logging.getLogger(repeats.PROXY_LOGGER)
    noise.attach()
    try:
        with caplog.at_level(logging.INFO):
            for _ in range(3):
                logger.warning(CLIENT_LINE)
                logger.warning(SERVER_LINE)
            logger.warning("something else")
            noise.flush(everything=True)
    finally:
        logger.removeFilter(noise)
    lines = [record.getMessage() for record in caplog.records]
    assert lines[:2] == [SERVER_LINE, "something else"]
    assert len(lines) == 3 and lines[2].startswith(SERVER_LINE + ": 2 more like this from ")


def test_noise_filter_is_attached_once():
    logger = logging.getLogger(repeats.PROXY_LOGGER)
    first, second = ProxyNoise(), ProxyNoise()
    first.attach()
    second.attach()
    try:
        assert [item for item in logger.filters if isinstance(item, ProxyNoise)] == [second]
    finally:
        logger.removeFilter(second)
