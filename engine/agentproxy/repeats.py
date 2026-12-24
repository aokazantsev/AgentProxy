import collections
import logging
import threading
import time

log = logging.getLogger("agentproxy.flows")

FIRST_SUMMARY_SECONDS = 10 * 60
NEXT_SUMMARY_SECONDS = 60 * 60
MAX_KEYS = 500
FLUSH_SECONDS = 60
CLIENT_TLS = "Client TLS handshake failed"
SERVER_TLS = "Server TLS handshake failed"
PROXY_LOGGER = "mitmproxy.proxy.server"


class Repeat:
    def __init__(self, now):
        self.count = 0
        self.since = now
        self.last = now
        self.due = now + FIRST_SUMMARY_SECONDS


class Repeats:
    def __init__(self, clock=time.time):
        self.clock = clock
        self._lock = threading.Lock()
        self._seen = collections.OrderedDict()
        self._evicted = []

    def is_first(self, key):
        now = self.clock()
        with self._lock:
            repeat = self._seen.get(key)
            if repeat is not None:
                if not repeat.count:
                    repeat.since = now
                repeat.count += 1
                repeat.last = now
                return False
            if len(self._seen) >= MAX_KEYS:
                old_key, old = self._seen.popitem(last=False)
                if old.count:
                    self._evicted.append((old_key, old.count, old.since, old.last))
            self._seen[key] = Repeat(now)
            return True

    def summaries(self, everything=False):
        now = self.clock()
        with self._lock:
            ready, self._evicted = self._evicted, []
            for key, repeat in self._seen.items():
                if repeat.count and (everything or now >= repeat.due):
                    ready.append((key, repeat.count, repeat.since, repeat.last))
                    repeat.count = 0
                    repeat.due = now + NEXT_SUMMARY_SECONDS
            return ready


def summary_text(count, since, last):
    def moment(value):
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(value))
    return "{0} more like this from {1} to {2}".format(count, moment(since), moment(last))


class ProxyNoise(logging.Filter):
    def __init__(self, repeats=None):
        super().__init__()
        self.repeats = repeats or Repeats()

    def filter(self, record):
        message = record.getMessage()
        if message.startswith(CLIENT_TLS):
            return False
        if message.startswith(SERVER_TLS):
            return self.repeats.is_first(message)
        return True

    def attach(self):
        logger = logging.getLogger(PROXY_LOGGER)
        for old in [item for item in logger.filters if isinstance(item, ProxyNoise)]:
            logger.removeFilter(old)
        logger.addFilter(self)

    def flush(self, everything=False):
        for message, count, since, last in self.repeats.summaries(everything):
            log.warning("%s: %s", " ".join(message.split())[:300], summary_text(count, since, last))
