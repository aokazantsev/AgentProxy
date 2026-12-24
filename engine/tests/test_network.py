import asyncio
import time
from types import SimpleNamespace

import pytest

from agentproxy import connection, device
from agentproxy.device import DeviceError, adb_over_network, wifi_state
from agentproxy.network import (HELD_ERROR, OFFLINE_ERROR, SILENT_ERROR, DeviceNetwork, is_internet_check, is_tls_alert,
                                parse_request_line)
from agentproxy.service import ProxyService, ToolError, call_tool
from agentproxy.speed import Hold, PacedReader, PacedWriter, SpeedLimits

from test_device import FakeAdb
from test_speed import FakeReader, FakeWriter, paced, until_flushed

BROWSER = "Mozilla/5.0 (Linux; Android 17) Chrome/150.0"
SYSTEM = "Dalvik/2.1.0 (Linux; U; Android 17; SM-A155F)"
IMS = ("  NetworkAgentInfo{network{157}  ni{MOBILE[LTE] CONNECTED extra: ims} nc{[ Transports: CELLULAR Capabilities: "
       "IMS&VALIDATED&INTERNET LinkUpBandwidth>=3357Kbps]}}\n")
WIFI = "  NetworkAgentInfo{{network{{171}}  ni{{WIFI CONNECTED extra: }} nc{{[ Transports: WIFI Capabilities: {0} Link]}}}}\n"
REQUEST = "  NetworkRequest [ REQUEST id=1, [ Transports: WIFI Capabilities: INTERNET&VALIDATED Uid: 1000 ] ]\n"


@pytest.mark.parametrize("host, port, agent, expected", [
    ("www.google.com", 443, SYSTEM, True), ("www.google.com", 443, BROWSER, False), ("www.google.com", 443, "", False),
    ("connectivitycheck.gstatic.com", 443, "", True), ("ConnectivityCheck.platform.hicloud.com", 443, SYSTEM, True),
    ("connectivitycheck.gstatic.com", 8891, SYSTEM, False), ("api.example.com", 443, SYSTEM, False),
    ("my.connectivitycheck.example.com", 443, SYSTEM, False)])
def test_internet_check_is_told_from_other_https(host, port, agent, expected):
    assert is_internet_check(host, port, agent) is expected


@pytest.mark.parametrize("data, expected", [
    (b"CONNECT api.example.com:443 HTTP/1.1\r\nHost: x\r\n\r\n", ("CONNECT", "https", "api.example.com", 443, "")),
    (b"CONNECT [::1]:8443 HTTP/1.1\r\n", ("CONNECT", "https", "::1", 8443, "")),
    (b"GET http://example.com/a?b=1 HTTP/1.1\r\n", ("GET", "http", "example.com", 80, "/a?b=1")),
    (b"POST http://example.com:81 HTTP/1.1\r\n", ("POST", "http", "example.com", 81, "/")),
    (b"\x16\x03\x01\x00", None), (b"GET /path HTTP/1.1\r\n", None), (b"GET http://a:port/ HTTP/1.1\r\n", None),
    (b"", None), (b"GET http://[bad/ HTTP/1.1\r\n", None)])
def test_request_line_of_a_held_connection(data, expected):
    assert parse_request_line(data) == expected


@pytest.mark.parametrize("text, expected", [
    (IMS + WIFI.format("NOT_METERED&INTERNET&VALIDATED&TRUSTED"), "validated"),
    (IMS + WIFI.format("INTERNET&PARTIAL_CONNECTIVITY"), "not_validated"),
    (IMS + REQUEST, "not_connected"), ("", "not_connected")])
def test_wifi_state_is_read_from_connected_networks_only(text, expected):
    assert wifi_state(text) == expected


def test_adb_over_network_is_recognized():
    assert adb_over_network("192.168.1.5:5555") and adb_over_network("adb-R58-abc._adb-tls-connect._tcp")
    assert not adb_over_network("R58X707W8GR") and not adb_over_network("emulator-5554")


class Reader(FakeReader):
    _eof = False


def held(reader, writer):
    hold = Hold(reader, writer)
    hold.on = True
    return hold


def test_held_reader_gives_data_after_release_and_drops_it_when_the_client_left():
    async def scenario(leave):
        reader = Reader(b"hello")
        hold = held(reader, FakeWriter())
        abandoned = []
        hold.on_abandoned = lambda data, since: abandoned.append(data)
        reading = asyncio.ensure_future(PacedReader(reader, hold).read(100))
        await asyncio.sleep(0.25)
        assert not reading.done()
        if leave:
            reader._eof = True
        else:
            hold.on = False
        return await asyncio.wait_for(reading, 1), abandoned
    assert asyncio.run(scenario(False)) == (b"hello", [])
    assert asyncio.run(scenario(True)) == (b"", [b"hello"])


@pytest.mark.parametrize("pace", [None, 8000])
def test_held_writer_keeps_bytes_and_the_ending_until_release(pace):
    async def scenario():
        fake = FakeWriter()
        hold = held(Reader(b""), fake)
        writer = PacedWriter(fake, lambda: None, hold)
        writer.pace = paced(pace) if pace else None
        writer.write(b"one")
        writer.write(b"two")
        writer.close()
        await asyncio.sleep(0.25)
        assert fake.pieces == [] and not fake.closed and writer.is_closing()
        hold.on = False
        await until_flushed(writer)
        assert fake.data == b"onetwo" and fake.closed
    asyncio.run(scenario())


def test_held_close_without_data_waits_and_ends_when_the_client_leaves():
    async def scenario():
        fake, reader = FakeWriter(), Reader(b"")
        writer = PacedWriter(fake, lambda: None, held(reader, fake))
        writer.close()
        await asyncio.sleep(0.15)
        assert not fake.closed and writer.pumping
        reader._eof = True
        await until_flushed(writer)
        assert fake.closed
    asyncio.run(scenario())


def flow(error=None):
    result = SimpleNamespace(client_conn=SimpleNamespace(id="c1"), metadata={}, error=error)
    return result


def linked(on=False, left=False, cut=False):
    limits = SpeedLimits()
    limits.links["c1"] = SimpleNamespace(cut=cut, hold=SimpleNamespace(on=on, left=left))
    return DeviceNetwork(limits, lambda client: "dev", lambda serial: 1)


@pytest.mark.parametrize("state, expected", [
    ({"cut": True}, OFFLINE_ERROR), ({"on": True, "left": True}, SILENT_ERROR), ({"on": True}, None), ({}, None)])
def test_broken_flow_names_the_network_only_when_it_is_the_cause(state, expected):
    broken = flow()
    linked(**state).error(broken)
    assert (broken.error.msg if broken.error else None) == expected


@pytest.mark.parametrize("active, status, expected", [(True, 200, HELD_ERROR), (False, 200, None), (True, 101, None)])
def test_answer_of_a_silent_device_is_marked(active, status, expected):
    network = linked()
    network.speeds.links["c1"].hold.active = active
    answered = flow()
    answered.response = SimpleNamespace(status_code=status)
    network.response(answered)
    assert (answered.error.msg if answered.error else None) == expected


@pytest.mark.parametrize("data, expected", [
    (b"\x15\x03\x03\x00\x1a" + b"0" * 26, True), (b"\x17\x03\x03\x00\x13" + b"0" * 19, True),
    (b"\x17\x03\x03\x01\x00" + b"0" * 256, False), (b"\x16\x03\x01\x02\x00" + b"0" * 512, False)])
def test_closing_an_idle_tls_connection_is_not_a_request(data, expected):
    assert is_tls_alert(data) is expected


def test_new_state_replaces_the_timer_of_the_old_one():
    async def scenario():
        network = DeviceNetwork(SpeedLimits(), lambda client: "dev", lambda serial: 1)
        network.set("dev", "offline", 1)
        network.set("dev", "silent", 60)
        await asyncio.sleep(1.2)
        assert network.state_of("dev") == "silent" and network.view()["dev"]["seconds_left"] <= 59
        network.set("dev", "offline", 1)
        await asyncio.sleep(1.2)
        assert network.state_of("dev") == "online" and network.view() == {}
    asyncio.run(scenario())


def test_simulated_failures_do_not_count_as_connection_problems():
    for error in (OFFLINE_ERROR, SILENT_ERROR):
        assert connection.classify({"error": error, "method": "CONNECT", "duration_ms": 9000}) == "cancelled"


class WifiAdb(FakeAdb):
    def __init__(self, **options):
        FakeAdb.__init__(self, **options)
        self.wifi_on = "1"
        self.dumps = [WIFI.format("INTERNET")]

    def answer(self, command):
        joined = " ".join(command)
        if joined.endswith("get global wifi_on"):
            return 0, self.wifi_on
        if "svc wifi" in joined:
            self.calls.append(command)
            failed = next((text for key, text in self.fail.items() if key in joined), None)
            return (1, failed) if failed else (0, "")
        if "dumpsys" in joined:
            return 0, self.dumps.pop(0) if len(self.dumps) > 1 else self.dumps[0]
        return FakeAdb.answer(self, command)


@pytest.fixture
def service(store, settings, tmp_path, monkeypatch):
    monkeypatch.setattr(device, "WIFI_OFF_SECONDS", 0)
    monkeypatch.setattr(device, "WIFI_POLL_SECONDS", 0)
    monkeypatch.setattr(device, "WIFI_WAIT_SECONDS", 0.2)
    result = ProxyService(store, settings, str(tmp_path), str(tmp_path), None)
    result.proxy_running = True
    result.device.runner = WifiAdb()
    result.device.finder = lambda configured: "adb"
    result.network = DeviceNetwork(SpeedLimits(), lambda client: None, lambda serial: 1)
    return result


def call(service, **arguments):
    return call_tool(service, "device_network", arguments)


def test_wifi_reconnect_reports_the_state_it_came_back_in(service):
    adb = service.device.runner
    adb.dumps = ["", WIFI.format("INTERNET")]
    assert service.device.reconnect_wifi("emu-1") == "not_validated"
    assert [command[-1] for command in adb.calls if "svc" in command] == ["disable", "enable"]
    adb.dumps = [""]
    assert service.device.reconnect_wifi("emu-1") == "not_connected"


def test_wifi_reconnect_is_refused_when_it_cannot_work(service):
    with pytest.raises(DeviceError, match="over the network"):
        service.device.reconnect_wifi("192.168.1.5:5555")
    service.device.runner.wifi_on = "0"
    with pytest.raises(DeviceError, match="Wi-Fi is off"):
        service.device.reconnect_wifi("emu-1")
    assert not [command for command in service.device.runner.calls if "svc" in command]


def test_failed_no_internet_leaves_the_device_online(service):
    async def scenario():
        await call_tool(service, "device_proxy", {"action": "enable"})
        service.device.runner.fail = {"svc wifi disable": "denied"}
        with pytest.raises(ToolError, match="The device network is online"):
            await call(service, state="no_internet")
        assert service.network.view() == {}
    asyncio.run(scenario())


def test_wifi_left_off_is_named_in_the_refusal(service):
    service.device.runner.fail = {"svc wifi enable": "denied"}
    with pytest.raises(DeviceError, match="may be left off"):
        service.device.reconnect_wifi("emu-1")


def test_other_devices_are_not_blocked_while_wifi_reconnects(service, monkeypatch):
    free = []
    monkeypatch.setattr(device.time, "sleep", lambda seconds: free.append(not service.device.lock.locked()))
    service.device.runner.dumps = ["", WIFI.format("INTERNET")]
    assert service.device.reconnect_wifi("emu-1") == "not_validated"
    assert free == [True, True]


def test_bad_arguments_and_pause_are_refused(service):
    async def scenario():
        for arguments, text in (({}, "state is required"), ({"state": "slow"}, "must be one of"),
                                ({"state": "offline", "duration_s": 0}, ">= 1"),
                                ({"state": "offline"}, "does not go through AgentProxy")):
            with pytest.raises(ToolError, match=text):
                await call(service, **arguments)
        service.paused_for = "charles"
        with pytest.raises(ToolError, match="Charles"):
            await call(service, state="offline")
    asyncio.run(scenario())


def test_online_without_serial_needs_one_changed_device(service):
    async def scenario():
        assert (await call(service, state="online"))["previous"] == "online"
        service.network.set("a", "offline")
        service.network.set("b", "silent")
        with pytest.raises(ToolError, match="several devices"):
            await call(service, state="online")
        assert (await call(service, state="online", serial="a"))["previous"] == "offline"
        assert (await call(service, state="online"))["serial"] == "b" and service.network.view() == {}
    asyncio.run(scenario())
