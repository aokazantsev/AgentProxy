import ctypes
import logging
import os
import sys
import threading
from ctypes import wintypes

log = logging.getLogger("agentproxy.firewall")

RULE_NAME = "AgentProxy Wi-Fi"
RULES_KEY = r"SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy\FirewallRules"
PRIVATE_KEY = r"SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy\StandardProfile"
DECLINED_FILE = "wifi-firewall-declined.txt"
ALLOWED = "allowed"
MISSING = "missing"
BLOCKED = "blocked"
DECLINED = "declined"
TCP = "6"
PRIVATE = "Private"
LOCAL_SUBNET = "localsubnet"
NARROWING_FIELDS = ("LPort", "RPort", "LPort2_10", "RPort2_10", "LA4", "IF", "Svc", "LUAuth", "RUAuth")
REMOTE_ADDRESS_FIELDS = ("RA4", "RA42")
PERMISSION_WAIT_MS = 60 * 1000
SEE_MASK_NOCLOSEPROCESS = 0x40
SEE_MASK_NOASYNC = 0x100
SW_HIDE = 0
ERROR_CANCELLED = 1223
WAIT_OBJECT = 0


class FirewallError(Exception):
    pass


class ShellExecuteInfo(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
                ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                ("dwHotKey", wintypes.DWORD), ("hIcon", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]


def parse_rule(text):
    fields = {}
    for part in text.split("|"):
        name, separator, value = part.partition("=")
        if separator:
            fields.setdefault(name, []).append(value)
    return fields


def read_rules():
    import winreg
    rules = []
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, RULES_KEY) as key:
        for index in range(winreg.QueryInfoKey(key)[1]):
            value = winreg.EnumValue(key, index)[1]
            if isinstance(value, str):
                rules.append(parse_rule(value))
    return rules


def private_firewall_on():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, PRIVATE_KEY) as key:
            return winreg.QueryValueEx(key, "EnableFirewall")[0] != 0
    except OSError:
        return True


def _first(rule, name):
    return rule.get(name, [""])[0]


def _same_program(rule, program):
    path = _first(rule, "App")
    return bool(path) and os.path.normcase(os.path.expandvars(path)) == os.path.normcase(program)


def _concerns(rule, program):
    return (_first(rule, "Active").upper() == "TRUE" and _first(rule, "Dir") == "In"
            and _first(rule, "Protocol") in ("", TCP) and PRIVATE in rule.get("Profile", [PRIVATE])
            and _same_program(rule, program))


def _opens_every_port(rule):
    if any(name in rule for name in NARROWING_FIELDS):
        return False
    limits = [value.lower() for name in REMOTE_ADDRESS_FIELDS for value in rule.get(name, [])]
    return not limits or LOCAL_SUBNET in limits


def judge(rules, program):
    found = [rule for rule in rules if _concerns(rule, program)]
    for rule in found:
        if _first(rule, "Action") == "Block":
            return BLOCKED, _first(rule, "Name")
    if any(_first(rule, "Action") == "Allow" and _opens_every_port(rule) for rule in found):
        return ALLOWED, None
    return MISSING, None


def _system(name):
    return os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", name)


def permission_command(program):
    if '"' in program or "%" in program:
        raise FirewallError("the path of the engine holds a character that cannot be passed to netsh")
    netsh = '"{0}" advfirewall firewall'.format(_system("netsh.exe"))
    delete = '{0} delete rule name="{1}"'.format(netsh, RULE_NAME)
    add = ('{0} add rule name="{1}" dir=in action=allow enable=yes profile=private protocol=tcp remoteip=localsubnet '
           'program="{2}"'.format(netsh, RULE_NAME, program))
    return _system("cmd.exe"), '/d /s /c "{0} & {1}"'.format(delete, add)


def removal_command():
    return _system("netsh.exe"), 'advfirewall firewall delete rule name="{0}"'.format(RULE_NAME)


def run_elevated(program, parameters):
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(ShellExecuteInfo)]
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    info = ShellExecuteInfo()
    info.cbSize = ctypes.sizeof(ShellExecuteInfo)
    info.fMask = SEE_MASK_NOCLOSEPROCESS | SEE_MASK_NOASYNC
    info.lpVerb = "runas"
    info.lpFile = program
    info.lpParameters = parameters
    info.nShow = SW_HIDE
    if not shell32.ShellExecuteExW(ctypes.byref(info)):
        error = ctypes.get_last_error()
        if error == ERROR_CANCELLED:
            return False
        raise FirewallError("the administrator prompt could not be opened, Windows error {0}".format(error))
    if not info.hProcess:
        raise FirewallError("the administrator command did not start")
    try:
        if kernel32.WaitForSingleObject(info.hProcess, PERMISSION_WAIT_MS) != WAIT_OBJECT:
            raise FirewallError("netsh did not finish in time")
    finally:
        kernel32.CloseHandle(info.hProcess)
    return True


class Firewall:
    def __init__(self, data_dir, program=None, rules=read_rules, enabled=private_firewall_on, elevate=run_elevated):
        self.declined_path = os.path.join(data_dir, DECLINED_FILE)
        self.program = os.path.realpath(program or sys.executable)
        self.rules = rules
        self.enabled = enabled
        self.elevate = elevate
        self.lock = threading.Lock()

    def state(self):
        try:
            if not self.enabled():
                return ALLOWED, None
            return judge(self.rules(), self.program)
        except OSError as error:
            log.warning("firewall rules unreadable: %s", type(error).__name__)
            return MISSING, None

    def view(self):
        state = self.state()[0]
        return DECLINED if state == MISSING and self.declined() else state

    def declined(self):
        return os.path.exists(self.declined_path)

    def request(self, again=False):
        with self.lock:
            state = self.state()[0]
            if state != MISSING:
                return state
            if self.declined() and not again:
                return DECLINED
            log.info("firewall permission asked")
            program, parameters = permission_command(self.program)
            if not self.elevate(program, parameters):
                self._remember_declined()
                log.info("firewall permission declined")
                return DECLINED
            state = self.state()[0]
            log.info("firewall permission: %s", state)
            if state == ALLOWED:
                self._forget_declined()
            return state

    def remove(self):
        with self.lock:
            if not self._has_own_rule():
                return True
            log.info("firewall rule removal asked")
            removed = self.elevate(*removal_command()) and not self._has_own_rule()
            log.info("firewall rule %s", "removed" if removed else "not removed")
            return removed

    def _has_own_rule(self):
        try:
            return any(_first(rule, "Name") == RULE_NAME for rule in self.rules())
        except OSError as error:
            raise FirewallError("the firewall rules are not readable: {0}".format(type(error).__name__))

    def _remember_declined(self):
        try:
            with open(self.declined_path, "w", encoding="ascii") as stream:
                stream.write("declined")
        except OSError as error:
            log.warning("%s not saved: %s", DECLINED_FILE, error.strerror or error)

    def _forget_declined(self):
        try:
            os.remove(self.declined_path)
        except FileNotFoundError:
            pass
        except OSError as error:
            log.warning("%s not removed: %s", DECLINED_FILE, error.strerror or error)
