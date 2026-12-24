import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from contextlib import contextmanager

from .deviceports import SERIAL_PATTERN, DevicePortError, valid_serial
from .flowlog import clean
from .wifi import Route, phone_networks

log = logging.getLogger("agentproxy.device")

ADB_TIMEOUT_SECONDS = 15
ERROR_CHARS = 300
PROXY_OFF = ("", "null", ":0")
ACTIONS = ("enable", "disable", "status")
VIA_WIFI = "wifi"
VIA_USB = "usb"
VIAS = (VIA_WIFI, VIA_USB)
EMULATOR_PREFIXES = ("emulator-", "127.0.0.1:", "localhost:")
EMULATOR_NOTE = "an emulator has no Wi-Fi of the local network, so its traffic goes through adb reverse"
PROBE_ATTEMPTS = 2
PROBE_SETTLE_SECONDS = 1
PROBE_DONE = "probe:done"
PROBE_COMMAND = ("if which nc >/dev/null 2>&1; then nc -w 3 {0} {1} </dev/null >/dev/null 2>&1; echo " + PROBE_DONE
                 + "; else echo probe:no-tool; fi")
ADDRESSES_COMMAND = "ip -4 -o addr show"
SECTION_MARK = "agentproxy:addresses"
PORT_REPLACED = ("another program took the port of this device, so it has a new one, and the device still points to the old "
                 "one: run device_proxy enable")
LEAVING_NETWORK = ("while the proxy is set the device needs this PC: away from this network its apps have no internet, and "
                   "only adb takes the proxy off, so run device_proxy disable before the device leaves")
NO_REVERSE_MARKERS = ("not found", "no such reverse", "nothing to remove")
WIFI_OFF_SECONDS = 2
WIFI_WAIT_SECONDS = 25
WIFI_POLL_SECONDS = 1
WIFI_CAPABILITIES = re.compile(r"^\s*NetworkAgentInfo.*?Transports: [A-Z_|&]*\bWIFI\b[A-Z_|& ]* Capabilities: (\S+)", re.M)
ADB_PATH_HOWTO = ("write the path with forward slashes (C:/Android/platform-tools/adb.exe): a single backslash breaks "
                  "settings.json; the engine reads the file at start, so restart it from the tray menu after the edit")


class DeviceError(Exception):
    def __init__(self, message, kind, undone=False):
        Exception.__init__(self, message)
        self.kind = kind
        self.undone = undone


USB_ADVICE = ("The device proxy was not changed. If the check does not depend on Wi-Fi, repeat with via=usb and say in "
              "the report that the traffic went over USB")


class PermissionNeeded(Exception):
    pass


def adb_candidates(configured, environ):
    if configured:
        return [configured]
    found = []
    on_path = shutil.which("adb")
    if on_path:
        found.append(on_path)
    roots = [environ.get("ANDROID_HOME"), environ.get("ANDROID_SDK_ROOT")]
    local = environ.get("LOCALAPPDATA")
    if local:
        roots.append(os.path.join(local, "Android", "Sdk"))
    for root in roots:
        if root:
            found.append(os.path.join(root, "platform-tools", "adb.exe" if os.name == "nt" else "adb"))
    return found


def find_adb(configured="", environ=None):
    environ = os.environ if environ is None else environ
    candidates = adb_candidates(configured, environ)
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
    if configured:
        raise DeviceError("adb_path in settings.json points to a missing file ({0}): ask the user to fix the path "
                          "or remove the setting to search PATH and the Android SDK; {1}".format(
                              clean(configured, ERROR_CHARS), ADB_PATH_HOWTO), "adb_path points to a missing file")
    raise DeviceError("adb not found: it is not on PATH and not in ANDROID_HOME, ANDROID_SDK_ROOT or "
                      "%LOCALAPPDATA%\\Android\\Sdk\\platform-tools. Install Android platform-tools, or ask the user "
                      "to put the full path of adb.exe into adb_path in settings.json; " + ADB_PATH_HOWTO,
                      "adb not found")


def reconnect_advice(command):
    serial = command[command.index("-s") + 1] if "-s" in command[:-1] else "<serial>"
    return ("replug it or run adb -s {0} reconnect (adb kill-server drops every connected device), then "
            "repeat".format(serial))


def run_command(command, timeout=ADB_TIMEOUT_SECONDS):
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    try:
        done = subprocess.run(command, capture_output=True, timeout=timeout, creationflags=flags)
    except subprocess.TimeoutExpired:
        raise DeviceError("adb did not answer within {0} s: the device may be asleep or the connection is stuck; "
                          "{1}".format(timeout, reconnect_advice(command)), "adb timed out")
    except OSError as error:
        raise DeviceError("adb could not be started: {0}".format(clean(error, ERROR_CHARS)), "adb could not be started")
    text = (done.stdout + done.stderr).decode("utf-8", "replace")
    return done.returncode, text


def parse_devices(text):
    devices = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2 and "\t" in line and SERIAL_PATTERN.fullmatch(parts[0]):
            devices.append((parts[0], parts[1]))
    return devices


def adb_over_network(serial):
    return ":" in serial or "_adb-tls-connect" in serial


def wifi_state(connectivity):
    for found in WIFI_CAPABILITIES.finditer(connectivity):
        capabilities = found.group(1).split("&")
        if "INTERNET" in capabilities:
            return "validated" if "VALIDATED" in capabilities else "not_validated"
    return "not_connected"


def is_emulator(serial):
    return serial.startswith(EMULATOR_PREFIXES)


def device_is_proxy_off(value):
    return value.strip() in PROXY_OFF


class DeviceControl:
    def __init__(self, get_settings, is_listening, runner=run_command, finder=find_adb, ports=None, wifi=None):
        self.get_settings = get_settings
        self.is_listening = is_listening
        self.runner = runner
        self.finder = finder
        self.ports = ports
        self.wifi = wifi
        self.released_via = {}
        self.lock = threading.Lock()

    def apply(self, action, serial, via=None):
        if action not in ACTIONS:
            raise DeviceError("action must be one of {0}".format(", ".join(ACTIONS)), "unknown action")
        if serial is not None and not valid_serial(serial):
            raise DeviceError("serial has an unexpected form; take it from device_proxy status or adb devices",
                              "bad serial")
        if via is not None and (via not in VIAS or action != "enable"):
            raise DeviceError("via goes with action enable and is one of {0}".format(", ".join(VIAS)), "bad via")
        try:
            return self._apply(action, serial, via)
        except PermissionNeeded:
            self.wifi.ask_permission()
        try:
            return self._apply(action, serial, via)
        except PermissionNeeded:
            raise DeviceError("the Windows Firewall rule disappeared right after it was added: repeat device_proxy "
                              "enable", "firewall rule not added")

    def _apply(self, action, serial, via):
        with self.lock:
            settings = self.get_settings()
            self.adb = self.finder(settings.adb_path)
            serial = self._pick(serial)
            port = settings.proxy_port
            address = "127.0.0.1:{0}".format(port)
            previous = self._proxy_value(serial)
            note = reachable = None
            if action == "enable":
                if not self.is_listening():
                    raise DeviceError("the AgentProxy proxy is not listening on port {0}, the device would lose its "
                                      "connection: check proxy_status and read_log, then repeat device_proxy enable "
                                      "once proxy_status reports running".format(port), "proxy not listening")
                via, note = self._choose(serial, via)
            route_before = self._route(serial)
            if action == "enable" and via == VIA_WIFI:
                phone, pc = self.wifi.locate(self._addresses(serial))
                self.wifi.require_access(pc)
            if action == "enable":
                target = self._assign(serial, port)
            else:
                target = self._known_port(serial, port)
            previous_target = self._reverse_target(serial, port)
            had_reverse = previous_target is not None and (action == "disable" or previous_target == target)
            if action == "enable" and via == VIA_WIFI:
                reachable, (answer, port_idle) = self._enable_wifi(
                    serial, port, Route(phone, pc, target), previous, previous_target,
                    lambda: self._state(serial, port, target, address))
            elif action == "enable":
                with self._undone_on_failure(serial, port, address, previous, previous_target):
                    self._enable(serial, port, target, address)
                    answer, port_idle = self._state(serial, port, target, address)
                self._forget_route(serial)
            else:
                if action == "disable":
                    self._disable(serial, port)
                    self._forget_route(serial)
                answer, port_idle = self._state(serial, port, target, address)
            if action != "status":
                self._forget_other_names(serial, previous.strip())
            answer["action"] = action
            answer["previous_proxy"] = None if device_is_proxy_off(previous) else previous.strip()
            answer["changed"] = action != "status" and (answer["previous_proxy"] != answer["device_proxy"]
                                                        or had_reverse != answer["reverse_active"]
                                                        or route_before != self._route(serial))
            if action == "enable" and via == VIA_WIFI:
                answer["reachable"] = reachable
            answer["hint"] = self._hint(action, answer, port_idle)
            if note:
                answer["hint"] = "{0}. {1}".format(note, answer["hint"])
            if action != "status":
                log.info("device proxy %s: proxy %s, via %s, reverse %s, pc port %s", action, self._proxy_kind(answer),
                         answer["via"] or "none", "on" if answer["reverse_active"] else "off", target or port)
            return answer

    def _choose(self, serial, via):
        if self.wifi is None:
            return VIA_USB, None
        if not is_emulator(serial):
            return via or VIA_WIFI, None
        if via == VIA_WIFI:
            raise DeviceError("{0}: repeat without via or with via=usb".format(EMULATOR_NOTE), "emulator over wifi")
        return VIA_USB, None if via else EMULATOR_NOTE

    def _route(self, serial):
        return self.wifi.routes.get(serial) if self.wifi is not None else None

    def _forget_route(self, serial):
        if self.wifi is not None:
            self.wifi.forget(serial)

    def _forget_other_names(self, serial, address):
        if self.wifi is not None:
            for other, route in self.wifi.routes.all().items():
                if other != serial and route.address == address:
                    self.wifi.forget(other)

    def _addresses(self, serial):
        return self._adb(serial, "shell", ADDRESSES_COMMAND)[1]

    def _enable_wifi(self, serial, port, route, previous, previous_target, read_state=lambda: None):
        known, was_open = self._route(serial), self.wifi.routes.is_open(serial)
        if not self.wifi.open(serial, route):
            self.wifi.restore(serial, known, was_open)
            raise DeviceError("the proxy did not start listening on port {0} of the Wi-Fi address of this PC: read_log "
                              "shows why; the device proxy was not changed".format(route.port), "wifi port not listening")
        try:
            reachable = self._probe(serial, route)
            if reachable is False:
                raise DeviceError("{0}. {1}".format(self._no_way_reason(serial, route), USB_ADVICE),
                                  "pc not reachable over wifi")
        except DeviceError:
            self.wifi.restore(serial, known, was_open)
            raise
        try:
            with self._undone_on_failure(serial, port, route.address, previous, previous_target):
                self._set_proxy(serial, route.address)
                if previous_target is not None:
                    self._remove_reverse(serial, port)
                state = read_state()
        except DeviceError as error:
            if error.undone:
                self.wifi.restore(serial, known, was_open)
            raise
        self.wifi.routes.set_problem(serial)
        return reachable, state

    def _probe(self, serial, route):
        started = time.time()
        for _ in range(PROBE_ATTEMPTS):
            _, text = self._adb(serial, "shell", PROBE_COMMAND.format(route.pc, route.port), check=False)
            deadline = time.monotonic() + PROBE_SETTLE_SECONDS
            while True:
                if (self.wifi.routes.seen(serial) or 0) >= started:
                    return True
                if PROBE_DONE not in text:
                    return None
                if time.monotonic() >= deadline:
                    break
                time.sleep(PROBE_SETTLE_SECONDS / 10)
        return False

    def _no_way_reason(self, serial, route):
        code, _ = self._adb(serial, "shell", "ping", "-c", "1", "-W", "2", route.pc, check=False)
        reason = ("the device pings this PC, but its connection to port {0} does not arrive: another firewall or antivirus "
                  "on this PC, or a VPN on the device".format(route.port) if code == 0 else
                  "nothing from the device arrives, not even ping: the access point isolates its clients (a guest "
                  "network), or a VPN on the device or this PC takes the local traffic")
        return "the device does not reach this PC over Wi-Fi though both are in the same network; " + reason

    def unreachable_reason(self, serial):
        with self.lock:
            route = self._route(serial)
            if route is None or not self.wifi.routes.is_open(serial):
                return None
            self.adb = self.finder(self.get_settings().adb_path)
            return self._no_way_reason(serial, route) if self._probe(serial, route) is False else None

    def check_routes(self):
        if self.wifi is None or not self.wifi.routes.all() or not self.lock.acquire(blocking=False):
            return
        try:
            ready = self._devices_to_follow()
            for serial, route in self.wifi.routes.all().items():
                if self._known_port(serial, route.port) != route.port:
                    self.wifi.close(serial)
                    self.wifi.routes.set_problem(serial, "pc port replaced", PORT_REPLACED)
                elif serial not in ready or not self._follow_route(serial):
                    self.wifi.reopen(serial, route)
        finally:
            self.lock.release()

    def _devices_to_follow(self):
        try:
            self.adb = self.finder(self.get_settings().adb_path)
            return self._ready_serials()
        except DeviceError as error:
            log.debug("wifi devices not read: %s", error.kind)
            return []

    def _follow_route(self, serial):
        route = self._route(serial)
        if route is None:
            return True
        try:
            _, text = self._adb(serial, "shell", "settings get global http_proxy && echo {0} && {1}".format(
                SECTION_MARK, ADDRESSES_COMMAND))
            value, mark, addresses = text.partition(SECTION_MARK)
            if not mark:
                return False
            if (value.strip().splitlines() or [""])[-1].strip() != route.address:
                self.wifi.forget(serial)
                log.info("device wifi, pc port %s: closed, the proxy on the device was taken off or replaced", route.port)
                return True
            self.wifi.follow(serial, route, addresses, lambda address: self._move_proxy(serial, address))
            return True
        except DeviceError as error:
            log.debug("wifi device check skipped: %s", error.kind)
            return False

    def reconnect_wifi(self, serial):
        if adb_over_network(serial):
            raise DeviceError("the device is connected to adb over the network, turning its Wi-Fi off would lose it: "
                              "connect it by USB, or use offline", "adb over the network")
        with self.lock:
            self.adb = self.finder(self.get_settings().adb_path)
            if self._global_setting(serial, "wifi_on") == "0":
                raise DeviceError("Wi-Fi is off on the device: turn it on and repeat, or use offline", "wifi off")
            self._adb(serial, "shell", "svc", "wifi", "disable")
        time.sleep(WIFI_OFF_SECONDS)
        try:
            with self.lock:
                self._adb(serial, "shell", "svc", "wifi", "enable")
        except DeviceError as error:
            raise DeviceError("Wi-Fi may be left off on the device, turn it on (svc wifi enable): {0}".format(error),
                              error.kind)
        deadline = time.monotonic() + WIFI_WAIT_SECONDS
        while True:
            with self.lock:
                state = wifi_state(self._adb(serial, "shell", "dumpsys", "connectivity")[1])
            if state != "not_connected" or time.monotonic() >= deadline:
                if state != "not_connected":
                    with self.lock:
                        self._follow_route(serial)
                return state
            time.sleep(WIFI_POLL_SECONDS)

    def release(self):
        with self.lock:
            port, address = self._prepare()
            released = []
            for serial in self._ready_serials():
                try:
                    route = self._route(serial)
                    value = self._proxy_value(serial).strip()
                    if value != address and (route is None or value != route.address):
                        continue
                    self._disable(serial, port)
                    self.released_via[serial] = VIA_USB if value == address else VIA_WIFI
                    self._forget_route(serial)
                    released.append(serial)
                    log.info("device proxy released: pc port %s", self._known_port(serial, port) or port)
                except DeviceError as error:
                    log.info("device release skipped: %s", error.kind)
            return released

    def restore(self, serials):
        with self.lock:
            port, address = self._prepare()
            ready = self._ready_serials()
            restored = []
            for serial in serials:
                if serial not in ready:
                    continue
                try:
                    previous = self._proxy_value(serial)
                    if not device_is_proxy_off(previous):
                        continue
                    target = self._assign(serial, port)
                    previous_target = self._reverse_target(serial, port)
                    if self.released_via.pop(serial, VIA_USB) == VIA_WIFI:
                        phone, pc = self.wifi.locate(self._addresses(serial))
                        self.wifi.require_access(pc)
                        self._enable_wifi(serial, port, Route(phone, pc, target), previous, previous_target)
                    else:
                        with self._undone_on_failure(serial, port, address, previous, previous_target):
                            self._enable(serial, port, target, address)
                    restored.append(serial)
                    log.info("device proxy restored: pc port %s", target)
                except DeviceError as error:
                    log.info("device restore skipped: %s", error.kind)
                except PermissionNeeded:
                    log.info("device restore skipped: no firewall rule")
            return restored

    def _prepare(self):
        settings = self.get_settings()
        self.adb = self.finder(settings.adb_path)
        return settings.proxy_port, "127.0.0.1:{0}".format(settings.proxy_port)

    def _assign(self, serial, port):
        if self.ports is None:
            return port
        try:
            return self.ports.ensure(serial)
        except DevicePortError as error:
            raise DeviceError(str(error), "device port: " + str(error))

    def _known_port(self, serial, port):
        return port if self.ports is None else self.ports.port_of(serial)

    def _ready_serials(self):
        _, text = self._adb(None, "devices")
        return [name for name, state in parse_devices(text) if state == "device"]

    def _adb(self, serial, *args, check=True):
        command = [self.adb] + (["-s", serial] if serial else []) + list(args)
        code, text = self.runner(command)
        if check and code != 0:
            step = " ".join(args[:4])
            raise DeviceError("adb {0} failed: {1}. Check the device with adb devices and repeat".format(
                step, clean(text, ERROR_CHARS) or "exit code {0}".format(code)),
                "adb {0} failed, exit code {1}".format(step, code))
        return code, text

    def _pick(self, serial):
        _, text = self._adb(None, "devices")
        devices = parse_devices(text)
        ready = [name for name, state in devices if state == "device"]
        if serial is not None:
            states = dict(devices)
            if serial not in states:
                raise DeviceError("device {0} is not connected: pass one of the connected devices ({1}) or reconnect it".format(
                    serial, ", ".join(name for name, _ in devices) or "none"), "device not connected")
            if states[serial] != "device":
                raise DeviceError(self._not_ready(serial, states[serial]), "device " + states[serial])
            return serial
        if len(ready) == 1:
            return ready[0]
        if not ready:
            if devices:
                raise DeviceError("; ".join(self._not_ready(name, state) for name, state in devices),
                                  "no ready device: " + ", ".join(sorted(set(state for _, state in devices))))
            raise DeviceError("no device: connect one by USB with debugging on, start an emulator, or adb connect "
                              "to a device on Wi-Fi, then repeat", "no device")
        raise DeviceError("several devices are connected ({0}): pass serial".format(", ".join(ready)),
                          "several devices")

    @staticmethod
    def _proxy_kind(state):
        if not state["device_proxy"]:
            return "off"
        return "agentproxy" if state["device_proxy"] == state["expected_proxy"] else "other"

    @staticmethod
    def _not_ready(serial, state):
        if state == "unauthorized":
            return "device {0} is unauthorized: ask the user to accept the debugging prompt on the device".format(serial)
        if state == "offline":
            return "device {0} is offline: replug it or run adb -s {0} reconnect".format(serial)
        return "device {0} is in state {1}, not ready: wait a few seconds and repeat, or replug it".format(serial, state)

    def _proxy_value(self, serial):
        return self._global_setting(serial, "http_proxy")

    def _global_setting(self, serial, name):
        _, text = self._adb(serial, "shell", "settings", "get", "global", name)
        return text.strip().splitlines()[-1] if text.strip() else ""

    def _reverse_target(self, serial, port):
        _, text = self._adb(serial, "reverse", "--list")
        pattern = re.compile(r"tcp:{0}\s+tcp:(\d+)\b".format(port))
        for line in text.splitlines():
            found = pattern.search(line)
            if found:
                return int(found.group(1))
        return None

    def _reverse_active(self, serial, port, target):
        return target is not None and self._reverse_target(serial, port) == target

    def _set_proxy(self, serial, value):
        self._adb(serial, "shell", "settings", "put", "global", "http_proxy", value)

    def _move_proxy(self, serial, address):
        try:
            self._set_proxy(serial, address)
        except DeviceError:
            if self._proxy_value(serial).strip() != address:
                raise

    def _enable(self, serial, port, target, address):
        self._adb(serial, "reverse", "tcp:{0}".format(port), "tcp:{0}".format(target))
        self._set_proxy(serial, address)

    @contextmanager
    def _undone_on_failure(self, serial, port, address, previous, previous_target):
        try:
            yield
        except DeviceError as error:
            undone = self._put_proxy_back(serial, address, previous)
            if undone:
                self._put_reverse_back(serial, port, previous_target)
                outcome = "The device proxy is as it was before the call"
            else:
                outcome = ("The device may still point to AgentProxy, so its way to this PC is not removed: once adb "
                           "answers, repeat device_proxy enable or run device_proxy disable")
                if not device_is_proxy_off(previous) and previous.strip() != address:
                    outcome += ". The proxy before the call was {0}".format(previous.strip())
            raise DeviceError("{0}. {1}".format(error, outcome), error.kind, undone)

    def _put_proxy_back(self, serial, address, previous):
        try:
            value = self._proxy_value(serial).strip()
            if value == address and previous.strip() != address:
                self._set_proxy(serial, ":0" if device_is_proxy_off(previous) else previous.strip())
                value = self._proxy_value(serial).strip()
        except DeviceError:
            return False
        return value != address

    def _put_reverse_back(self, serial, port, previous_target):
        local = "tcp:{0}".format(port)
        arguments = ("--remove", local) if previous_target is None else (local, "tcp:{0}".format(previous_target))
        try:
            self._adb(serial, "reverse", *arguments, check=False)
        except DeviceError as error:
            log.info("adb reverse not put back: %s", error.kind)

    def _disable(self, serial, port):
        self._set_proxy(serial, ":0")
        self._remove_reverse(serial, port)

    def _remove_reverse(self, serial, port):
        code, text = self._adb(serial, "reverse", "--remove", "tcp:{0}".format(port), check=False)
        if code != 0 and not any(marker in text.lower() for marker in NO_REVERSE_MARKERS):
            raise DeviceError("the device proxy is set as asked, but adb reverse --remove failed: {0}. Run adb reverse --list "
                              "and remove the leftover by hand".format(clean(text, ERROR_CHARS)),
                              "adb reverse --remove failed, exit code {0}".format(code))

    def _state(self, serial, port, target, address):
        value = self._proxy_value(serial)
        proxy = None if device_is_proxy_off(value) else value.strip()
        route = self._route(serial)
        if route is not None and proxy == route.address:
            return self._wifi_state(serial, port, target, route), False
        reverse = self._reverse_active(serial, port, target)
        listening = self.is_listening()
        port_idle = (listening and self.ports is not None and target is not None
                     and not self.ports.is_listening(target))
        listening = listening and not port_idle
        return {
            "serial": serial,
            "via": VIA_USB if proxy == address else None,
            "device_proxy": proxy,
            "expected_proxy": address,
            "pc_port": target,
            "reverse_active": reverse,
            "proxy_listening": listening,
            "ready": proxy == address and reverse and listening,
        }, port_idle

    def _wifi_state(self, serial, port, target, route):
        addresses = self._addresses(serial)
        is_open = self.wifi.routes.is_open(serial)
        listening = self.is_listening() and is_open
        leads_here, problem = self.wifi.way(route, addresses)
        if problem is None and not is_open:
            problem = self.wifi.routes.problem(serial)
        return {
            "serial": serial,
            "via": VIA_WIFI,
            "device_proxy": route.address,
            "expected_proxy": route.address,
            "pc_port": target,
            "phone_address": route.phone,
            "pc_address": route.pc,
            "wifi_connected": bool(phone_networks(addresses)),
            "wifi_problem": problem,
            "reverse_active": self._reverse_active(serial, port, target),
            "proxy_listening": listening,
            "ready": listening and leads_here,
        }

    @staticmethod
    def _wifi_hint(state):
        if state["ready"] and state.get("reachable", True) is None:
            return ("the device proxy points to this PC over Wi-Fi, but the device has no tool to test the way: do "
                    "something in the app and run check_connection; " + LEAVING_NETWORK)
        if state["ready"]:
            return ("the device proxy points to this PC over Wi-Fi, turning Wi-Fi off really cuts the traffic; apps that "
                    "read the proxy only at start need a restart; HTTPS needs the AgentProxy certificate on the device "
                    "(agentproxy skill, connecting a device); " + LEAVING_NETWORK)
        if not state["wifi_connected"]:
            return ("Wi-Fi is off on the device or not connected: with the traffic over Wi-Fi its apps have no network "
                    "now, as in a real outage; turn Wi-Fi on (svc wifi enable) or run device_proxy enable with via=usb")
        if state["wifi_problem"]:
            return state["wifi_problem"]
        if not state["proxy_listening"]:
            return ("the device points to this PC over Wi-Fi, but the proxy is not listening there, so the device has no "
                    "connection: check proxy_status and read_log, run device_proxy enable or disable")
        return ("the Wi-Fi address of the device or of this PC has changed: it is corrected by itself within a minute, or run "
                "device_proxy enable now")

    @classmethod
    def _hint(cls, action, state, port_idle):
        if action == "disable":
            if state["device_proxy"]:
                return "the device proxy is still set: check the device and repeat"
            return None
        if state["via"] == VIA_WIFI:
            return cls._wifi_hint(state)
        if state["ready"]:
            return ("the device proxy and adb reverse point to AgentProxy; apps that read the proxy only at start need "
                    "a restart; HTTPS needs the AgentProxy certificate on the device (agentproxy skill, connecting a "
                    "device)")
        if state["device_proxy"] == state["expected_proxy"] and port_idle:
            return ("the proxy does not listen on this device's port {0}: read_log shows why; restarting the engine "
                    "opens it again".format(state["pc_port"]))
        if state["device_proxy"] == state["expected_proxy"] and not state["proxy_listening"]:
            return ("the device points to AgentProxy but the proxy is not listening, so the device has no "
                    "connection: check proxy_status and read_log, or run device_proxy disable")
        if state["device_proxy"] and state["device_proxy"] != state["expected_proxy"]:
            if state["pc_port"] and state["device_proxy"].endswith(":{0}".format(state["pc_port"])):
                return ("the device points to {0}, an earlier Wi-Fi address of AgentProxy: run device_proxy enable, or "
                        "disable to give it its internet back".format(state["device_proxy"]))
            return "the device uses another proxy ({0}): run device_proxy enable to switch it to AgentProxy".format(
                state["device_proxy"])
        if state["device_proxy"] and state["pc_port"] is None:
            return ("the device has no port of its own on the PC (it was routed by an older AgentProxy or by hand, "
                    "or forgotten after 32 newer devices): its traffic does not arrive or is not marked with the "
                    "device; run device_proxy enable")
        if state["device_proxy"] and not state["reverse_active"]:
            return ("adb reverse does not lead to this device's port {0} on the PC (missing, left by an older "
                    "AgentProxy on the shared port, or the port moved because it was busy at engine start): its "
                    "traffic is not marked with the device or does not arrive; run device_proxy enable".format(
                        state["pc_port"]))
        return "the device proxy is off: run device_proxy enable to route its traffic through AgentProxy"
