import time

from .device import USB_ADVICE, DeviceError, PermissionNeeded
from .firewall import ALLOWED, BLOCKED, DECLINED, RULE_NAME, FirewallError
from .wifi import Route, phone_networks

LISTEN_WAIT_SECONDS = 5
LISTEN_POLL_SECONDS = 0.1
WIFI_OFF = "Wi-Fi is off on the device or it has no address"
NO_RULE = "Windows Firewall has no rule that lets the device reach this PC"
NOT_PRIVATE = ("the network of this PC is not marked Private in Windows, so the device may not reach it; the user can mark "
               "a trusted home network as Private in the Windows network settings, do not change it yourself")
VPN_TAKES_NETWORK = ("a VPN on this PC takes the traffic to the local network, so the device cannot be reached; the user "
                     "decides whether to turn the VPN off or allow the local network in it")
BLOCKING_RULE = ("the Windows Firewall rule «{0}» blocks incoming connections to the AgentProxy engine, and a blocking rule "
                 "wins over an allowing one: only the user removes it (Windows Defender Firewall, inbound rules)")
DIFFERENT_NETWORKS = "the device and this PC are in different networks"
NOT_LISTENING = "the proxy did not start listening on the Wi-Fi address of this PC: read_log shows why"


def refusal(text, kind):
    return DeviceError("{0}. {1}".format(text, USB_ADVICE), kind)


class WifiLink:
    def __init__(self, routes, firewall, network, publish, is_listening, wait=LISTEN_WAIT_SECONDS):
        self.routes = routes
        self.firewall = firewall
        self.network = network
        self.publish = publish
        self.is_listening = is_listening
        self.wait = wait

    def locate(self, addresses_text):
        phones = phone_networks(addresses_text)
        if not phones:
            raise refusal(WIFI_OFF, "wifi off")
        for phone in phones:
            pc = self.network.towards(str(phone.ip))
            if pc is not None and self._inside(pc, phone):
                return str(phone.ip), pc
        if any(self._inside(address, phone) for address in self.network.addresses() for phone in phones):
            raise refusal(VPN_TAKES_NETWORK, "vpn takes the local network")
        raise refusal(DIFFERENT_NETWORKS + ": connect both to the same network, a guest Wi-Fi is usually a separate one",
                      "different networks")

    @staticmethod
    def _inside(address, phone):
        try:
            return type(phone.ip)(address) in phone.network
        except ValueError:
            return False

    def require_access(self, pc):
        if not self.network.is_private(pc, fresh=True):
            raise refusal(NOT_PRIVATE, "network not private")
        state, rule = self.firewall.state()
        if state == BLOCKED:
            raise refusal(BLOCKING_RULE.format(rule), "firewall blocks")
        if state != ALLOWED:
            raise PermissionNeeded()

    def ask_permission(self):
        try:
            state = self.firewall.request()
        except FirewallError as error:
            raise refusal("{0}, and it was not added: {1}".format(NO_RULE, error), "firewall rule not added")
        if state == ALLOWED:
            return
        if state == DECLINED:
            raise refusal("{0} and the administrator prompt was declined or timed out; it is not shown again by "
                          "itself. The user can add the rule «{1}» in the tray menu: «Разрешить Wi-Fi в брандмауэре…»".format(
                              NO_RULE, RULE_NAME), "firewall permission declined")
        raise refusal("{0}: netsh did not add it, state {1}".format(NO_RULE, state), "firewall rule not added")

    def open(self, serial, route):
        self.routes.put(serial, route)
        self.publish()
        deadline = time.monotonic() + self.wait
        while not self.is_listening(route.pc, route.port):
            if time.monotonic() >= deadline:
                return False
            time.sleep(LISTEN_POLL_SECONDS)
        return True

    def restore(self, serial, previous, was_open):
        if previous is None:
            self.forget(serial)
            return
        self.routes.put(serial, previous, was_open)
        self.publish()

    def forget(self, serial):
        if self.routes.get(serial) is not None:
            self.routes.drop(serial)
            self.publish()

    def close(self, serial):
        if self.routes.is_open(serial):
            self.routes.close(serial)
            self.publish()

    def reopen(self, serial, route):
        if not self.network.is_local(route.pc):
            self.close(serial)
            self.routes.set_problem(serial, "address of this PC is gone",
                                    "this PC no longer has the address the device points to: connect the device to adb "
                                    "on the same network, the proxy address is corrected within a minute, or run "
                                    "device_proxy enable")
            return
        if not self._reachable_from_network(serial, route.pc):
            return
        if self.routes.is_open(serial) or self.open(serial, route):
            self.routes.set_problem(serial)
            return
        self.close(serial)
        self.routes.set_problem(serial, "not listening", NOT_LISTENING)

    def way(self, route, addresses_text):
        try:
            phone, pc = self.locate(addresses_text)
        except DeviceError as error:
            return False, self._without_advice(error)
        problem = self.network_problem(pc)[1]
        return problem is None and (phone, pc) == (route.phone, route.pc), problem

    @staticmethod
    def _without_advice(error):
        return ("{0}: run device_proxy enable once it is fixed, or device_proxy disable to give the device its internet "
                "back".format(str(error).split(". " + USB_ADVICE)[0]))

    def follow(self, serial, route, addresses_text, set_proxy):
        if not self.network.is_local(route.pc):
            self.close(serial)
        if not phone_networks(addresses_text):
            self.routes.set_problem(serial, "wifi off", WIFI_OFF + ": its apps have no way to the proxy")
            return
        try:
            phone, pc = self.locate(addresses_text)
        except DeviceError as error:
            self.routes.set_problem(serial, error.kind, self._without_advice(error))
            return
        if pc != route.pc:
            self._move(serial, route, Route(phone, pc, route.port), set_proxy)
            return
        if phone != route.phone:
            route = Route(phone, pc, route.port)
            self.routes.put(serial, route, self.routes.is_open(serial))
        self.reopen(serial, route)

    def _move(self, serial, route, target, set_proxy):
        if not self._reachable_from_network(serial, target.pc):
            return
        if not self.open(serial, target):
            self.restore(serial, route, False)
            self.routes.set_problem(serial, "not listening", NOT_LISTENING)
            return
        try:
            set_proxy(target.address)
        except DeviceError:
            self.restore(serial, route, False)
            raise
        self.routes.set_problem(serial)

    def network_problem(self, pc):
        if not self.network.is_private(pc):
            return "network not private", NOT_PRIVATE
        state, rule = self.firewall.state()
        if state == BLOCKED:
            return "firewall blocks", BLOCKING_RULE.format(rule)
        if state != ALLOWED:
            return "no firewall rule", NO_RULE + ": run device_proxy enable"
        return None, None

    def _reachable_from_network(self, serial, pc):
        kind, text = self.network_problem(pc)
        if kind is not None:
            self.routes.set_problem(serial, kind, text)
        return kind is None
