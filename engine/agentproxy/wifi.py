import ipaddress
import json
import logging
import os
import re
import socket
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass

from .deviceports import HIGHEST_PORT, MAX_DEVICES, valid_serial

log = logging.getLogger("agentproxy.wifi")

FILE_NAME = "wifi-devices.json"
WIFI_ADDRESS = re.compile(r"^\d+:\s+s?wlan\d+\s+inet\s+(\d+\.\d+\.\d+\.\d+)/(\d+)", re.M)
PRIVATE_NETWORK = 1
CATEGORY_TIMEOUT_SECONDS = 20
CATEGORY_KEEP_SECONDS = 300
ANY_PORT = 9


@dataclass(frozen=True)
class Route:
    phone: str
    pc: str
    port: int

    @property
    def address(self):
        return "{0}:{1}".format(self.pc, self.port)


def phone_networks(text):
    return [ipaddress.ip_interface("{0}/{1}".format(*found.groups())) for found in WIFI_ADDRESS.finditer(text)]


def address_towards(target):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect((target, ANY_PORT))
            return probe.getsockname()[0]
        except OSError:
            return None


def is_local_address(address):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind((address, 0))
            return True
        except OSError:
            return False


def local_addresses():
    try:
        return socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        return []


def network_category(address):
    program = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0",
                           "powershell.exe")
    script = ("(Get-NetIPAddress -IPAddress {0} | Select-Object -First 1 | ForEach-Object {{ Get-NetConnectionProfile "
              "-InterfaceIndex $_.InterfaceIndex }}).NetworkCategory.value__".format(ipaddress.ip_address(address)))
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    try:
        done = subprocess.run([program, "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True,
                              timeout=CATEGORY_TIMEOUT_SECONDS, creationflags=flags, stdin=subprocess.DEVNULL)
        return int(done.stdout.decode("ascii", "replace").strip())
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        log.warning("network profile not read: %s", type(error).__name__)
        return None


class PcNetwork:
    def __init__(self, towards=address_towards, is_local=is_local_address, addresses=local_addresses,
                 category=network_category):
        self.towards = towards
        self.is_local = is_local
        self.addresses = addresses
        self.read_category = category
        self._categories = {}

    def is_private(self, address, fresh=False):
        known = self._categories.get(address)
        if fresh or known is None or time.monotonic() - known[0] > CATEGORY_KEEP_SECONDS:
            known = self._categories[address] = (time.monotonic(), self.read_category(address))
        return known[1] in (PRIVATE_NETWORK, None)


class WifiRoutes:
    def __init__(self, directory):
        self.path = os.path.join(directory, FILE_NAME)
        self.lock = threading.Lock()
        self._routes = self._read()
        self._open = set()
        self._seen = {}
        self._problems = {}

    def _read(self):
        try:
            with open(self.path, encoding="utf-8-sig") as stream:
                raw = json.load(stream)
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as error:
            log.warning("%s unreadable, devices on Wi-Fi are forgotten: %s", FILE_NAME, type(error).__name__)
            return {}
        entries = raw.get("devices") if isinstance(raw, dict) else None
        routes = {}
        for serial, entry in (entries.items() if isinstance(entries, dict) else ()):
            try:
                route = Route(str(ipaddress.IPv4Address(entry["phone"])), str(ipaddress.IPv4Address(entry["pc"])),
                              entry["port"])
            except (KeyError, TypeError, ValueError):
                continue
            if valid_serial(serial) and type(route.port) is int and 1024 <= route.port <= HIGHEST_PORT:
                routes[serial] = route
        return dict(list(routes.items())[-MAX_DEVICES:])

    def _write(self):
        temporary = self.path + ".tmp"
        try:
            with open(temporary, "w", encoding="utf-8") as stream:
                json.dump({"devices": {serial: asdict(route) for serial, route in self._routes.items()}}, stream,
                          indent=1)
            os.replace(temporary, self.path)
        except OSError as error:
            log.warning("%s not saved: %s", FILE_NAME, error.strerror or error)

    def get(self, serial):
        with self.lock:
            return self._routes.get(serial)

    def all(self):
        with self.lock:
            return dict(self._routes)

    def put(self, serial, route, listening=True):
        with self.lock:
            changed = self._routes.get(serial) != route
            self._routes[serial] = route
            self._mark(serial, listening)
            if changed:
                self._write()

    def drop(self, serial):
        with self.lock:
            known = self._routes.pop(serial, None)
            self._open.discard(serial)
            self._problems.pop(serial, None)
            self._seen.pop(serial, None)
            if known is not None:
                self._write()

    def _mark(self, serial, listening):
        if listening:
            self._open.add(serial)
        else:
            self._open.discard(serial)

    def is_open(self, serial):
        with self.lock:
            return serial in self._open

    def close(self, serial):
        with self.lock:
            self._open.discard(serial)

    def addresses(self):
        with self.lock:
            return sorted(route.address for serial, route in self._routes.items() if serial in self._open)

    def problem(self, serial):
        with self.lock:
            return self._problems.get(serial, (None, None))[1]

    def set_problem(self, serial, kind=None, text=None):
        with self.lock:
            if serial not in self._routes:
                return
            port = self._routes[serial].port
            known = self._problems.pop(serial, (None, None))[0]
            if kind is not None:
                self._problems[serial] = (kind, text)
        if known != kind:
            log.info("device wifi, pc port %s: %s", port, kind or "works again")

    def admit(self, sockname, peername):
        with self.lock:
            for serial, route in self._routes.items():
                if serial in self._open and (route.pc, route.port) == tuple(sockname[:2]):
                    if route.phone != peername[0]:
                        return False
                    self._seen[serial] = time.time()
                    return True
        return False

    def seen(self, serial):
        with self.lock:
            return self._seen.get(serial)

    def view(self):
        now = time.time()
        with self.lock:
            view = {}
            for serial, route in self._routes.items():
                seen = self._seen.get(serial)
                view[serial] = {"phone_address": route.phone, "pc_address": route.pc, "pc_port": route.port,
                                "listening": serial in self._open,
                                "problem": self._problems.get(serial, (None, None))[1],
                                "last_connection_seconds_ago": max(int(now - seen), 0) if seen else None}
            return view
