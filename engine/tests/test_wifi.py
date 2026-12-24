import asyncio
import json
import os
from types import SimpleNamespace

import pytest

from agentproxy import connection, device
from agentproxy.device import DeviceControl, DeviceError
from agentproxy.deviceports import DeviceListeners, DevicePorts
from agentproxy.engine import create_master, proxy_modes
from agentproxy.firewall import ALLOWED, BLOCKED, DECLINED, MISSING
from agentproxy.flowlog import Throttle
from agentproxy.guard import WifiGuard
from agentproxy.network import DeviceNetwork
from agentproxy.rules import RuleSet
from agentproxy.service import ProxyService, ToolError, call_tool
from agentproxy.settings import Settings
from agentproxy.speed import SpeedLimits
from agentproxy.wifi import FILE_NAME, PcNetwork, Route, WifiRoutes, is_local_address, phone_networks
from agentproxy.wifilink import WifiLink

from test_device import FakeAdb
from test_device_ports import InstantLoop

PHONE = "S-1"
SECOND = "S-2"
EMULATOR = "emulator-5554"
PC = "192.168.7.10"
USB = "127.0.0.1:8890"
ADDRESSES = ("1: lo    inet 127.0.0.1/8 scope host lo\n"
             "30: rmnet1    inet 10.20.30.40/30 scope global rmnet1\n"
             "53: wlan0    inet {0}/24 brd 192.168.7.255 scope global dynamic wlan0\\       valid_lft 250sec\n")


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(device, "PROBE_SETTLE_SECONDS", 0.05)


class Phone(FakeAdb):
    def __init__(self, serials=(PHONE,)):
        FakeAdb.__init__(self, {serial: "device" for serial in serials})
        self.address = {serial: "192.168.7.{0}".format(21 + index) for index, serial in enumerate(serials)}
        self.routes = None
        self.reaches = True
        self.has_nc = True
        self.pings = True

    def answer(self, command):
        if command[1] != "-s" or command[3] != "shell" or command[4] in ("settings", "svc", "dumpsys"):
            return FakeAdb.answer(self, command)
        serial, args = command[2], command[3:]
        self.calls.append(command)
        for key, message in self.fail.items():
            if " ".join(args).startswith(key):
                return 1, message
        if args[1] == "ping":
            return (0 if self.pings else 1), ""
        script = args[1]
        if "nc -w" in script:
            if not self.has_nc:
                return 0, "probe:no-tool\n"
            words = script.split(" nc -w 3 ")[1].split()
            if self.reaches:
                self.connect(serial, words[0], int(words[1]))
            return 0, device.PROBE_DONE + "\n"
        addresses = ADDRESSES.format(self.address[serial]) if self.address[serial] else ""
        if script.startswith("settings get"):
            return 0, "{0}\n{1}\n{2}".format(self.proxy.get(serial, "null"), device.SECTION_MARK, addresses)
        return 0, addresses

    def connect(self, serial, pc, port):
        return self.routes.admit((pc, port), (self.address[serial], 40000))


class Wall:
    def __init__(self, state=ALLOWED, after=ALLOWED):
        self.now = state
        self.after = after
        self.requests = 0

    def state(self):
        return (self.now, "Python" if self.now == BLOCKED else None)

    def view(self):
        return self.now

    def request(self):
        self.requests += 1
        self.now = self.after
        return self.after


class Setup:
    def __init__(self, directory, adb=None, wall=None, listening=True):
        self.adb = adb or Phone()
        self.wall = wall or Wall()
        self.pc = PC
        self.local = {PC}
        self.category = 1
        self.listening = listening
        self.modes = []
        self.categories_read = 0
        self.routes = self.adb.routes = WifiRoutes(str(directory))
        ports = DevicePorts(str(directory), 8890, 8891, lambda port: True)
        listeners = DeviceListeners(ports, lambda known: self.modes.append(proxy_modes(known, self.routes.addresses())),
                                    lambda port: port is not None, lambda: False, InstantLoop(), wait=0.05)
        self.network = PcNetwork(lambda phone: self.pc, lambda address: address in self.local,
                                 lambda: sorted(self.local), self.read_category)
        self.link = WifiLink(self.routes, self.wall, self.network, listeners.publish,
                             lambda host, port: self.listening, wait=0.05)
        self.control = DeviceControl(lambda: Settings(), lambda: True, runner=self.adb, finder=lambda path: "adb",
                                     ports=listeners, wifi=self.link)

    def read_category(self, address):
        self.categories_read += 1
        return self.category

    def enable(self, serial=PHONE, via=None):
        return self.control.apply("enable", serial, via)

    def writes(self):
        return [call[-1] for call in self.adb.calls if call[3:7] == ["shell", "settings", "put", "global"]]


@pytest.fixture
def setup(tmp_path):
    return Setup(tmp_path)


def refused(setup, text, kind, **arguments):
    with pytest.raises(DeviceError, match=text) as caught:
        setup.enable(**arguments)
    assert caught.value.kind == kind
    return str(caught.value)


def test_enable_without_via_goes_over_wifi_without_reverse(setup):
    answer = setup.enable()
    assert setup.adb.proxy[PHONE] == PC + ":8892" and setup.adb.reverse.get(PHONE, []) == []
    assert (answer["via"], answer["ready"], answer["reachable"], answer["changed"]) == ("wifi", True, True, True)
    assert (answer["phone_address"], answer["pc_address"], answer["pc_port"]) == ("192.168.7.21", PC, 8892)
    assert setup.modes[-1] == ["regular", "regular@8892", "regular@192.168.7.10:8892"]
    assert "only adb takes the proxy off" in answer["hint"]


def test_enable_twice_over_wifi_changes_nothing(setup):
    setup.enable()
    assert setup.enable()["changed"] is False


def test_repeated_enable_switches_the_way_both_ways_and_leaves_nothing_behind(setup):
    setup.enable(via="usb")
    assert setup.adb.proxy[PHONE] == USB and setup.adb.reverse[PHONE] == [8890]
    assert setup.routes.all() == {}
    over_wifi = setup.enable()
    assert over_wifi["via"] == "wifi" and setup.adb.reverse[PHONE] == []
    over_usb = setup.enable(via="usb")
    assert (over_usb["via"], over_usb["ready"], over_usb["changed"]) == ("usb", True, True)
    assert setup.adb.reverse[PHONE] == [8890] and setup.routes.all() == {}
    assert setup.modes[-1] == ["regular", "regular@8892"]


def test_disable_clears_the_proxy_and_closes_the_port(setup):
    setup.enable()
    answer = setup.control.apply("disable", PHONE)
    assert setup.adb.proxy[PHONE] == ":0" and answer["via"] is None and answer["device_proxy"] is None
    assert setup.routes.all() == {} and setup.modes[-1] == ["regular", "regular@8892"]


def test_disable_that_fails_keeps_the_port_for_the_device(setup):
    setup.enable()
    setup.adb.fail["shell settings put"] = "error: closed"
    with pytest.raises(DeviceError):
        setup.control.apply("disable", PHONE)
    assert setup.routes.is_open(PHONE)


def test_two_devices_one_over_wifi_and_one_over_usb(tmp_path):
    setup = Setup(tmp_path, Phone((PHONE, SECOND)))
    setup.enable()
    setup.enable(serial=SECOND, via="usb")
    assert setup.control.apply("status", PHONE)["via"] == "wifi"
    assert setup.control.apply("status", SECOND)["via"] == "usb"
    setup.control.apply("disable", SECOND)
    assert setup.control.apply("status", PHONE)["ready"] is True


def test_emulator_takes_usb_by_itself_and_says_why(tmp_path):
    setup = Setup(tmp_path, Phone((EMULATOR,)))
    answer = setup.enable(serial=EMULATOR)
    assert answer["via"] == "usb" and answer["hint"].startswith("an emulator has no Wi-Fi")
    assert refused(setup, "via=usb", "emulator over wifi", serial=EMULATOR, via="wifi")


@pytest.mark.parametrize("action, via", [("enable", "bluetooth"), ("disable", "wifi"), ("status", "usb")])
def test_via_is_checked(setup, action, via):
    with pytest.raises(DeviceError, match="via goes with action enable"):
        setup.control.apply(action, PHONE, via)
    assert setup.adb.calls == []


def vpn(setup):
    setup.pc = "10.8.0.2"


def other_network(setup):
    setup.pc, setup.local = "192.168.0.5", {"192.168.0.5"}


@pytest.mark.parametrize("breakage, text, kind", [
    (lambda setup: setup.adb.address.update({PHONE: None}), "Wi-Fi is off on the device", "wifi off"),
    (vpn, "a VPN on this PC takes", "vpn takes the local network"),
    (other_network, "different networks", "different networks"),
    (lambda setup: setattr(setup, "category", 0), "not marked Private", "network not private"),
    (lambda setup: setattr(setup.wall, "now", BLOCKED), "rule «Python» blocks", "firewall blocks"),
    (lambda setup: (setattr(setup.wall, "now", MISSING), setattr(setup.wall, "after", DECLINED)),
     "declined or timed out", "firewall permission declined"),
    (lambda setup: (setattr(setup.wall, "now", MISSING), setattr(setup.wall, "after", MISSING)),
     "netsh did not add it", "firewall rule not added"),
    (lambda setup: setattr(setup.adb, "reaches", False), "but its connection to port 8892 does not arrive",
     "pc not reachable over wifi"),
    (lambda setup: (setattr(setup.adb, "reaches", False), setattr(setup.adb, "pings", False)), "isolates its clients",
     "pc not reachable over wifi"),
])
def test_wifi_that_cannot_work_is_refused_before_the_device_is_touched(setup, breakage, text, kind):
    setup.adb.proxy[PHONE] = "10.0.0.5:3128"
    breakage(setup)
    message = refused(setup, text, kind)
    assert "The device proxy was not changed" in message and "via=usb" in message
    assert setup.writes() == [] and setup.adb.proxy[PHONE] == "10.0.0.5:3128"
    assert setup.routes.all() == {} and not any("192.168" in mode for mode in (setup.modes or [[]])[-1])


def test_port_that_does_not_open_is_refused(tmp_path):
    setup = Setup(tmp_path, listening=False)
    refused(setup, "did not start listening on port 8892 of the Wi-Fi address", "wifi port not listening")
    assert setup.routes.all() == {} and setup.writes() == []


def test_missing_firewall_rule_is_asked_once_and_the_enable_goes_on(setup):
    setup.wall.now = MISSING
    assert setup.enable()["ready"] is True
    setup.enable()
    assert setup.wall.requests == 1


def test_firewall_prompt_does_not_hold_other_calls(setup):
    setup.wall.now = MISSING
    held = []
    ask = setup.wall.request
    setup.wall.request = lambda: held.append(setup.control.lock.locked()) or ask()
    setup.enable()
    assert held == [False]


def test_device_without_a_probe_tool_is_enabled_with_the_way_unchecked(setup):
    setup.adb.has_nc = False
    answer = setup.enable()
    assert answer["ready"] is True and answer["reachable"] is None
    assert "no tool to test the way" in answer["hint"]


def test_failed_proxy_write_puts_everything_back(setup):
    setup.enable(via="usb")
    normal = setup.adb.answer

    def refuse_wifi(command):
        return (1, "closed") if command[-1].startswith(PC) else normal(command)
    setup.adb.answer = refuse_wifi
    with pytest.raises(DeviceError, match="as it was before the call"):
        setup.enable()
    assert setup.adb.proxy[PHONE] == USB and setup.adb.reverse[PHONE] == [8890] and setup.routes.all() == {}


def test_failed_switch_to_usb_keeps_the_device_on_wifi(setup):
    setup.enable()
    setup.adb.fail["reverse tcp:8890"] = "error: closed"
    with pytest.raises(DeviceError):
        setup.enable(via="usb")
    del setup.adb.fail["reverse tcp:8890"]
    assert setup.control.apply("status", PHONE)["ready"] is True


def test_port_stays_open_while_the_device_may_point_to_it(setup):
    normal = setup.adb.answer

    def silent_after_write(command):
        if command[-1].startswith(PC):
            normal(command)
            setup.adb.answer = lambda later: (1, "device offline")
            return 1, "device offline"
        return normal(command)
    setup.adb.answer = silent_after_write
    with pytest.raises(DeviceError, match="may still point to AgentProxy"):
        setup.enable()
    assert setup.routes.is_open(PHONE)


def test_state_that_cannot_be_read_after_the_switch_puts_everything_back(setup):
    setup.enable(via="usb")
    normal = setup.adb.answer
    failed = []

    def lose_one_read(command):
        if setup.adb.proxy[PHONE].startswith(PC) and command[-1] == "http_proxy" and not failed:
            failed.append(command)
            return 1, "adb timed out"
        return normal(command)
    setup.adb.answer = lose_one_read
    with pytest.raises(DeviceError, match="as it was before the call"):
        setup.enable()
    assert failed and setup.adb.proxy[PHONE] == USB and setup.adb.reverse[PHONE] == [8890]
    assert setup.routes.all() == {}


def test_settings_that_do_not_answer_yet_do_not_close_the_port(setup):
    setup.enable()
    setup.adb.fail["shell settings get global http_proxy &&"] = "cmd: Can't find service: settings"
    setup.control.check_routes()
    assert setup.routes.is_open(PHONE) and setup.routes.get(PHONE).address == PC + ":8892"


@pytest.mark.parametrize("change, kind, text", [
    (lambda setup: (setattr(setup, "category", 0), setup.network._categories.clear()), "network not private",
     "not marked Private"),
    (lambda setup: setattr(setup.wall, "now", MISSING), "no firewall rule", "no rule"),
    (lambda setup: setattr(setup.wall, "now", BLOCKED), "firewall blocks", "rule «Python» blocks")])
def test_open_port_names_a_network_or_a_rule_that_changed_later(setup, caplog, change, kind, text):
    setup.enable()
    change(setup)
    caplog.clear()
    with caplog.at_level("INFO"):
        setup.control.check_routes()
        setup.control.check_routes()
    assert [record.getMessage() for record in caplog.records] == ["device wifi, pc port 8892: " + kind]
    state = setup.control.apply("status", PHONE)
    assert state["ready"] is False and text in state["wifi_problem"] and text in state["hint"]
    setup.category, setup.wall.now = 1, ALLOWED
    setup.network._categories.clear()
    setup.control.check_routes()
    assert setup.routes.problem(PHONE) is None and setup.control.apply("status", PHONE)["ready"] is True


def test_pc_away_from_the_network_and_wifi_off_are_logged_once(setup, caplog):
    setup.enable()
    setup.local.clear()
    setup.adb.address[PHONE] = None
    caplog.clear()
    with caplog.at_level("INFO"):
        for _ in range(3):
            setup.control.check_routes()
    assert [record.getMessage() for record in caplog.records] == ["device wifi, pc port 8892: wifi off"]


@pytest.mark.parametrize("change, text, still_open", [
    (vpn, "a VPN on this PC takes", True), (other_network, "different networks", False)])
def test_status_names_a_network_that_no_longer_leads_to_the_pc(setup, change, text, still_open):
    setup.enable()
    change(setup)
    for _ in range(2):
        state = setup.control.apply("status", PHONE)
        assert state["ready"] is False and text in state["wifi_problem"] and text in state["hint"]
        setup.control.check_routes()
    assert setup.routes.is_open(PHONE) is still_open
    setup.pc, setup.local = PC, {PC}
    setup.control.check_routes()
    assert setup.routes.is_open(PHONE) and setup.control.apply("status", PHONE)["ready"] is True


def test_status_does_not_repeat_a_problem_that_is_gone(setup):
    setup.enable()
    address = setup.adb.address[PHONE]
    setup.adb.address[PHONE] = None
    setup.control.check_routes()
    setup.adb.address[PHONE] = address
    state = setup.control.apply("status", PHONE)
    assert state["ready"] is True and state["wifi_problem"] is None
    setup.enable()
    assert setup.routes.problem(PHONE) is None


def test_move_that_is_not_allowed_keeps_naming_the_reason(setup, caplog):
    setup.enable()
    setup.pc, setup.local = "192.168.7.11", {PC, "192.168.7.11"}
    setup.wall.now = MISSING
    caplog.clear()
    with caplog.at_level("INFO"):
        setup.control.check_routes()
        setup.control.check_routes()
    assert [record.getMessage() for record in caplog.records] == ["device wifi, pc port 8892: no firewall rule"]


def test_move_that_was_written_but_not_confirmed_keeps_the_device(setup):
    setup.enable()
    setup.pc, setup.local = "192.168.7.11", {"192.168.7.11"}
    normal = setup.adb.answer

    def write_and_time_out(command):
        code, text = normal(command)
        return (1, "adb timed out") if command[-1].startswith("192.168.7.11:") else (code, text)
    setup.adb.answer = write_and_time_out
    setup.control.check_routes()
    assert setup.adb.proxy[PHONE] == "192.168.7.11:8892"
    assert setup.routes.get(PHONE).pc == "192.168.7.11" and setup.routes.is_open(PHONE)


@pytest.mark.parametrize("action, via", [("disable", None), ("enable", "usb"), ("enable", None)])
def test_same_phone_under_another_name_leaves_no_open_port_behind(tmp_path, action, via):
    setup = Setup(tmp_path, Phone((PHONE, SECOND)))
    setup.enable()
    setup.adb.address[SECOND], setup.adb.proxy[SECOND] = setup.adb.address[PHONE], setup.adb.proxy[PHONE]
    del setup.adb.devices[PHONE]
    setup.control.apply(action, SECOND, via)
    assert PHONE not in setup.routes.all() and "regular@192.168.7.10:8892" not in setup.modes[-1]


def test_closed_route_does_not_shadow_the_device_that_got_its_port(tmp_path):
    routes = WifiRoutes(str(tmp_path))
    routes.put(PHONE, Route("192.168.7.21", PC, 8892), False)
    routes.put(SECOND, Route("192.168.7.22", PC, 8892))
    assert routes.admit((PC, 8892), ("192.168.7.22", 1)) and not routes.admit((PC, 8892), ("192.168.7.21", 1))


def test_open_port_that_was_given_to_another_device_is_closed(setup):
    setup.enable()
    setup.control.ports.ports._ports = {PHONE: 8899}
    setup.control.check_routes()
    assert not setup.routes.is_open(PHONE) and setup.modes[-1] == ["regular", "regular@8892"]


def test_status_tells_a_real_outage_from_a_fault(setup):
    setup.enable()
    setup.adb.address[PHONE] = None
    state = setup.control.apply("status", PHONE)
    assert state["ready"] is False and state["wifi_connected"] is False and "as in a real outage" in state["hint"]


def test_forgotten_wifi_address_is_named(setup):
    setup.enable()
    setup.routes.drop(PHONE)
    assert "an earlier Wi-Fi address of AgentProxy" in setup.control.apply("status", PHONE)["hint"]


def test_check_follows_the_new_address_of_the_device(setup):
    setup.enable()
    setup.adb.address[PHONE] = "192.168.7.99"
    assert setup.adb.connect(PHONE, PC, 8892) is False
    setup.control.check_routes()
    assert setup.routes.get(PHONE).phone == "192.168.7.99" and setup.adb.connect(PHONE, PC, 8892) is True
    assert len(setup.writes()) == 1


def test_check_moves_the_device_to_the_new_address_of_the_pc(setup):
    setup.enable()
    setup.pc, setup.local = "192.168.7.11", {"192.168.7.11"}
    setup.control.check_routes()
    assert setup.adb.proxy[PHONE] == "192.168.7.11:8892"
    assert setup.modes[-1] == ["regular", "regular@8892", "regular@192.168.7.11:8892"]
    assert setup.control.apply("status", PHONE)["ready"] is True


@pytest.mark.parametrize("value", ["10.0.0.5:3128", ":0", "127.0.0.1:8890"])
def test_check_leaves_a_proxy_it_did_not_write_and_closes_the_port(setup, value):
    setup.enable()
    setup.adb.proxy[PHONE] = value
    setup.pc, setup.local = "192.168.7.11", {"192.168.7.11"}
    setup.control.check_routes()
    assert setup.adb.proxy[PHONE] == value and len(setup.writes()) == 1
    assert setup.routes.all() == {} and setup.modes[-1] == ["regular", "regular@8892"]


def test_check_without_wifi_devices_does_not_call_adb(setup):
    setup.enable(via="usb")
    setup.adb.calls.clear()
    setup.control.check_routes()
    assert setup.adb.calls == []


def test_quiet_check_only_reads_and_logs_nothing(setup, caplog):
    setup.enable()
    setup.adb.calls.clear()
    caplog.clear()
    with caplog.at_level("INFO"):
        for _ in range(3):
            setup.control.check_routes()
    assert not caplog.records and len(setup.writes()) == 0
    assert len(setup.adb.calls) == 6 and setup.categories_read == 1


def test_check_gives_way_to_a_running_call(setup):
    setup.enable()
    setup.adb.calls.clear()
    with setup.control.lock:
        setup.control.check_routes()
    assert setup.adb.calls == []


def test_wifi_turned_off_is_reported_and_forgotten_when_it_returns(setup, caplog):
    setup.enable()
    address = setup.adb.address[PHONE]
    setup.adb.address[PHONE] = None
    caplog.clear()
    with caplog.at_level("INFO"):
        setup.control.check_routes()
        setup.control.check_routes()
    assert "Wi-Fi is off" in setup.routes.view()[PHONE]["problem"] and setup.routes.is_open(PHONE)
    assert [record.getMessage() for record in caplog.records] == ["device wifi, pc port 8892: wifi off"]
    setup.adb.address[PHONE] = address
    setup.control.check_routes()
    assert setup.routes.view()[PHONE]["problem"] is None


def test_restarted_engine_opens_the_port_without_adb(tmp_path):
    Setup(tmp_path).enable()
    again = Setup(tmp_path)
    assert again.routes.addresses() == []
    again.adb.devices = {}
    again.control.check_routes()
    assert again.modes[-1] == ["regular", "regular@8892", "regular@192.168.7.10:8892"]


@pytest.mark.parametrize("change, text", [
    (lambda setup: setup.local.clear(), "no longer has the address"),
    (lambda setup: setattr(setup, "category", 0), "not marked Private"),
    (lambda setup: setattr(setup.wall, "now", MISSING), "no rule"),
    (lambda setup: setattr(setup, "listening", False), "did not start listening")])
def test_restarted_engine_does_not_open_the_port_where_it_must_not(tmp_path, change, text):
    Setup(tmp_path).enable()
    again = Setup(tmp_path)
    again.adb.devices = {}
    change(again)
    again.control.check_routes()
    assert text in again.routes.view()[PHONE]["problem"] and again.routes.addresses() == []
    assert again.wall.requests == 0


def test_device_whose_port_was_taken_by_another_program_is_named(tmp_path):
    Setup(tmp_path).enable()
    again = Setup(tmp_path)
    again.control.ports.ports._ports = {PHONE: 8899}
    again.adb.proxy[PHONE] = PC + ":8892"
    again.control.check_routes()
    assert again.routes.addresses() == [] and "run device_proxy enable" in again.routes.view()[PHONE]["problem"]
    assert again.enable()["device_proxy"] == PC + ":8899"


def test_charles_takes_the_proxy_off_and_returns_the_same_way(tmp_path):
    setup = Setup(tmp_path, Phone((PHONE, SECOND)))
    setup.enable()
    setup.enable(serial=SECOND, via="usb")
    assert sorted(setup.control.release()) == [PHONE, SECOND]
    assert setup.adb.proxy == {PHONE: ":0", SECOND: ":0"} and setup.routes.all() == {}
    assert sorted(setup.control.restore([PHONE, SECOND])) == [PHONE, SECOND]
    assert setup.adb.proxy == {PHONE: PC + ":8892", SECOND: USB}


def test_charles_return_never_opens_the_administrator_prompt(setup):
    setup.enable()
    setup.control.release()
    setup.wall.now = MISSING
    assert setup.control.restore([PHONE]) == [] and setup.wall.requests == 0


def test_routes_survive_a_broken_file_and_bad_entries(tmp_path):
    path = os.path.join(str(tmp_path), FILE_NAME)
    with open(path, "w") as stream:
        stream.write("{broken")
    assert WifiRoutes(str(tmp_path)).all() == {}
    good = {"phone": "192.168.7.21", "pc": PC, "port": 8892}
    with open(path, "w") as stream:
        json.dump({"devices": {PHONE: good, SECOND: dict(good, pc="nonsense"), "S-3": dict(good, port=True),
                               "S-4": {}, "bad serial": good}}, stream)
    assert WifiRoutes(str(tmp_path)).all() == {PHONE: Route("192.168.7.21", PC, 8892)}


def test_only_wlan_addresses_count_as_wifi():
    assert [str(phone) for phone in phone_networks(ADDRESSES.format("192.168.7.21"))] == ["192.168.7.21/24"]
    assert phone_networks("") == []


def test_local_address_check_uses_this_pc():
    assert is_local_address("127.0.0.1") is True and is_local_address("203.0.113.7") is False


def service_for(setup, store, tmp_path):
    service = ProxyService(store, Settings(), str(tmp_path), str(tmp_path / "certs"), RuleSet(str(tmp_path)))
    service.proxy_running = True
    service.device = setup.control
    service.wifi = setup.link
    service.network = DeviceNetwork(SpeedLimits(), lambda client: None, lambda serial: 8892)
    return service


def call(service, name, **arguments):
    return asyncio.run(call_tool(service, name, arguments))


def test_tool_passes_via_and_status_shows_the_device(setup, store, tmp_path):
    service = service_for(setup, store, tmp_path)
    assert call(service, "device_proxy", action="enable")["via"] == "wifi"
    view = call(service, "proxy_status")["device_wifi"]
    assert view["firewall"] == ALLOWED and view["devices"][PHONE]["listening"] is True
    assert view["devices"][PHONE]["last_connection_seconds_ago"] == 0
    service.proxy_running = False
    assert call(service, "proxy_status")["device_wifi"]["devices"][PHONE]["listening"] is False
    service.proxy_running = True
    assert call(service, "device_proxy", action="enable", via="usb")["via"] == "usb"
    with pytest.raises(ToolError, match="via goes with"):
        call(service, "device_proxy", action="enable", via="cable")


def test_check_connection_names_the_broken_way(setup, store, tmp_path):
    service = service_for(setup, store, tmp_path)
    call(service, "device_proxy", action="enable")
    assert call(service, "check_connection")["verdict"] == "no_traffic"
    setup.adb.reaches = False
    answer = call(service, "check_connection")
    assert answer["verdict"] == "device_not_routed" and answer["device"]["via"] == "wifi"
    assert any("does not reach this PC over Wi-Fi" in hint for hint in answer["hints"])
    assert connection.build_hints(answer, 8890)


def test_simulated_network_works_over_wifi_and_needs_wifi_on(setup, store, tmp_path):
    service = service_for(setup, store, tmp_path)
    call(service, "device_proxy", action="enable")
    assert call(service, "device_network", state="offline")["state"] == "offline"
    assert call(service, "check_connection")["verdict"] == "network_simulated"
    call(service, "device_network", state="online")
    setup.adb.address[PHONE] = None
    with pytest.raises(ToolError, match="as in a real outage"):
        call(service, "device_network", state="offline")


def test_guard_lets_in_only_the_device_of_the_port(tmp_path):
    routes = WifiRoutes(str(tmp_path))
    routes.put(PHONE, Route("192.168.7.21", PC, 8892))
    routes.put(SECOND, Route("192.168.7.22", PC, 8893))
    guard = WifiGuard(routes, Throttle())

    def connect(sockname, peer):
        client = SimpleNamespace(sockname=sockname, peername=(peer, 50000), error=None)
        guard.client_connected(client)
        return client.error is None
    assert connect((PC, 8892), "192.168.7.21") and connect((PC, 8893), "192.168.7.22")
    assert not connect((PC, 8892), "192.168.7.22") and not connect((PC, 8892), PC)
    assert not connect((PC, 8890), "192.168.7.21") and not connect(("192.168.0.5", 8892), "192.168.7.21")
    assert connect(("127.0.0.1", 8892), "127.0.0.1")
    routes.drop(PHONE)
    assert not connect((PC, 8892), "192.168.7.21")


def test_stranger_gets_nothing_from_a_real_port(tmp_path):
    async def ask(source, port):
        try:
            reader, writer = await asyncio.open_connection("127.0.0.2", port, local_addr=(source, 0))
        except OSError:
            return None
        try:
            writer.write(b"GET http://127.0.0.1:1/ HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            return await asyncio.wait_for(reader.read(100), 10)
        except OSError:
            return b""
        finally:
            writer.close()

    async def scenario():
        from conftest import free_port
        port, common = free_port(), free_port()
        routes = WifiRoutes(str(tmp_path))
        routes.put(PHONE, Route("127.0.0.4", "127.0.0.2", port))
        master = create_master(Settings(proxy_port=common), str(tmp_path / "certs"))
        master.addons.add(WifiGuard(routes, Throttle()))
        running = asyncio.ensure_future(master.run())
        await asyncio.sleep(0.3)
        master.options.update(mode=proxy_modes((port,), routes.addresses()))
        for _ in range(50):
            own = await ask("127.0.0.4", port)
            if own is not None:
                break
            await asyncio.sleep(0.1)
        stranger = await ask("127.0.0.3", port)
        master.options.update(mode=proxy_modes((port,)))
        for _ in range(50):
            closed = await ask("127.0.0.4", port)
            if closed is None:
                break
            await asyncio.sleep(0.1)
        master.shutdown()
        await running
        return own, stranger, closed

    own, stranger, closed = asyncio.run(scenario())
    assert own.startswith(b"HTTP/1.1 502") and stranger == b"" and closed is None
