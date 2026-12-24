import asyncio
import logging
import time
from functools import partial
from urllib.parse import urlsplit

from .guard import OWN_PORT_MARK

log = logging.getLogger("agentproxy.network")

ONLINE = "online"
OFFLINE = "offline"
SILENT = "silent"
NO_INTERNET = "no_internet"
STATES = (ONLINE, OFFLINE, SILENT, NO_INTERNET)
NETWORK_MARK = "agentproxy_network"
ERROR_PREFIX = "device_network: "
OFFLINE_ERROR = ERROR_PREFIX + "the device is offline, AgentProxy closed the connection"
SILENT_ERROR = ERROR_PREFIX + "the device network is silent, nothing got through until the client closed the connection"
HELD_ERROR = ERROR_PREFIX + "the answer came while the device network was silent, the app gets it only if it waits for online"
HTTPS_PORT = 443
SWITCHING_PROTOCOLS = 101
SYSTEM_CLIENT = "Dalvik/"
SHARED_CHECK_HOSTS = ("www.google.com",)
CHECK_HOST_PREFIX = "connectivitycheck."
MAX_REQUEST_LINE = 8192
TLS_ALERT = b"\x15"
SEALED_ALERT_SIZE = 24


def is_internet_check(host, port, user_agent):
    host = host.lower()
    return port == HTTPS_PORT and (host.startswith(CHECK_HOST_PREFIX)
                                   or host in SHARED_CHECK_HOSTS and user_agent.startswith(SYSTEM_CLIENT))


def is_tls_alert(data):
    return data[:1] == TLS_ALERT or len(data) <= SEALED_ALERT_SIZE


def parse_request_line(data):
    parts = data[:MAX_REQUEST_LINE].split(b"\r\n", 1)[0].decode("latin-1").split(" ")
    if len(parts) != 3 or not parts[2].startswith("HTTP/"):
        return None
    method, target, _ = parts
    try:
        address = urlsplit("//" + target if method == "CONNECT" else target)
        host, port = address.hostname, address.port
    except ValueError:
        return None
    if not host:
        return None
    if method == "CONNECT":
        return method, "https", host, port or HTTPS_PORT, ""
    path = (address.path or "/") + ("?" + address.query if address.query else "")
    return method, address.scheme, host, port or 80, path


class NetworkState:
    def __init__(self, state, now, duration=None):
        self.state = state
        self.since = now
        self.until = now + duration if duration else None
        self.timer = None


class DeviceNetwork:
    def __init__(self, speeds, device_of, port_of, record=None):
        self.speeds = speeds
        self.device_of = device_of
        self.port_of = port_of
        self.record = record
        self.states = {}

    def state_of(self, serial):
        entry = self.states.get(serial)
        return entry.state if entry is not None else ONLINE

    def view(self, serial=None):
        now = time.time()
        return {name: {"state": entry.state, "seconds": max(int(now - entry.since), 0),
                       "seconds_left": max(int(entry.until - now), 0) if entry.until else None}
                for name, entry in self.states.items() if serial in (None, name)}

    def set(self, serial, state, duration=None, reason=""):
        previous = self.states.pop(serial, None)
        if previous is not None and previous.timer is not None:
            previous.timer.cancel()
        entry = None
        if state != ONLINE:
            entry = self.states[serial] = NetworkState(state, time.time(), duration)
            if duration:
                entry.timer = asyncio.get_running_loop().call_later(duration, self._expire, serial, entry)
        links = [link for link in list(self.speeds.links.values()) if self.device_of(link.client) == serial
                 and not link.hold.left]
        for link in links:
            self._apply(link, state)
        used = sum(link.reader.received for link in links)
        if previous is not None or entry is not None:
            log.info("device network %s: pc port %s, open connections %s%s%s", state, self.port_of(serial), used,
                     ", for {0} s".format(duration) if duration else "", reason)
        return used

    def reset(self, serial=None, reason=""):
        for name in [serial] if serial is not None else list(self.states):
            if name in self.states:
                self.set(name, ONLINE, reason=reason)

    def _expire(self, serial, entry):
        if self.states.get(serial) is entry:
            self.set(serial, ONLINE, reason=", the time is over")

    def _apply(self, link, state):
        link.hold.switch(state == SILENT)
        if state == SILENT:
            link.hold.on_abandoned = partial(self._abandoned, link)
        elif state != ONLINE:
            link.cut = True
            link.writer.abort()

    def _link(self, client):
        return self.speeds.get(client.id)

    def client_connected(self, client):
        link = self._link(client)
        if link is not None and self.state_of(self.device_of(client)) == SILENT:
            self._apply(link, SILENT)

    def http_connect(self, flow):
        request = flow.request
        if flow.metadata.get(OWN_PORT_MARK):
            return
        if self._refuse(flow):
            self._write(flow.client_conn, ("CONNECT", "https", request.host, request.port, ""),
                        request.timestamp_start, OFFLINE_ERROR)
            return
        link = self._link(flow.client_conn)
        if link is not None:
            link.target = (request.host, request.port)
            link.internet_check = is_internet_check(request.host, request.port, request.headers.get("user-agent", ""))

    def tls_clienthello(self, data):
        link = self._link(data.context.client)
        if link is not None and link.internet_check:
            data.ignore_connection = True

    def requestheaders(self, flow):
        if not flow.metadata.get(OWN_PORT_MARK):
            self._refuse(flow)

    def response(self, flow):
        from mitmproxy.flow import Error
        link = self._link(flow.client_conn)
        if link is not None and link.hold.active and flow.response.status_code != SWITCHING_PROTOCOLS:
            flow.error = Error(HELD_ERROR)

    def error(self, flow):
        self._explain(flow)

    def websocket_end(self, flow):
        self._explain(flow)

    def _refuse(self, flow):
        if self.state_of(self.device_of(flow.client_conn)) not in (OFFLINE, NO_INTERNET):
            return False
        flow.metadata[NETWORK_MARK] = True
        flow.kill()
        return True

    def _explain(self, flow):
        from mitmproxy.flow import Error
        link = self._link(flow.client_conn)
        if flow.metadata.get(NETWORK_MARK) or link is not None and link.cut:
            flow.error = Error(OFFLINE_ERROR)
        elif link is not None and link.hold.on and link.hold.left:
            flow.error = Error(SILENT_ERROR)

    def _abandoned(self, link, data, held_since):
        if link.target and is_tls_alert(data):
            return
        target = ("CONNECT", "https") + link.target + ("",) if link.target else parse_request_line(data)
        if target is not None:
            self._write(link.client, target, held_since, OFFLINE_ERROR if link.cut else SILENT_ERROR)

    def _write(self, client, target, started, error):
        if self.record is not None:
            self.record(client, target, started, error)
