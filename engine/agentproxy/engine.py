import argparse
import asyncio
import ctypes
import json
import logging
import os
import platform
import secrets
import socket
import sys
import threading
import time
import warnings
from dataclasses import replace

from . import VERSION, calls, logs, paths
from . import settings as settings_module
from .api import make_app
from .charles import PAUSED_FOR, CharlesYield, charles_running
from .claude import integration
from .cutter import install as install_body_cutting
from .deviceports import DeviceListeners, DevicePorts
from .flowlog import FlowLog, Throttle
from .firewall import Firewall
from .guard import OwnPortsGuard, WifiGuard
from .eventrules import EventStreams
from .injector import StreamLookup, WebSocketInjector
from .monitorpins import MonitorPins
from .network import DeviceNetwork
from .recorder import Recorder
from .repeats import FLUSH_SECONDS, ProxyNoise
from .rewriter import Rewriter
from .speed import SpeedLimits, install as install_speed_limits
from .rules import MAX_FILE_BYTES, RuleSet
from .service import ProxyService
from .store import FlowStore
from .streamhost import StreamHost
from .wifi import PcNetwork, WifiRoutes
from .watchdog import RUNTIME_FILE, Watchdog, report_previous_run
from .wifilink import WifiLink

log = logging.getLogger("agentproxy.engine")

EXIT_OK = 0
EXIT_CRASH = 1
EXIT_PORT_BUSY = 3
EXIT_DATA_DIR = 4
LOCAL_HOST = "127.0.0.1"
PROBE_INTERVAL_SECONDS = 5
STARTUP_PROBE_SECONDS = 0.25
CLOSE_PORTS_SECONDS = 5
WIFI_CHECK_SECONDS = 30
WIFI_FIRST_CHECK_SECONDS = 1


def port_problem(host, port):
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        probe.bind((host, port))
    except OSError as error:
        return str(error)
    finally:
        probe.close()
    return None


def proxy_listening(host, port):
    try:
        with socket.create_connection((host, port), timeout=1):
            return True
    except OSError:
        return False


def watch_parent(pid, on_exit):
    synchronize = 0x00100000
    infinite = 0xFFFFFFFF
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(synchronize, False, pid)
    if not handle:
        log.warning("parent process %s not found; stopping", pid)
        on_exit()
        return

    def wait():
        kernel32.WaitForSingleObject(handle, infinite)
        kernel32.CloseHandle(handle)
        log.info("parent process %s exited; stopping", pid)
        on_exit()

    threading.Thread(target=wait, name="parent-watch", daemon=True).start()


def write_runtime(data_dir, payload):
    path = os.path.join(data_dir, RUNTIME_FILE)
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8") as stream:
        json.dump(payload, stream)
    os.replace(temporary, path)
    return path


async def probe_proxy(service):
    seen_listening = False
    while True:
        epoch = service.listen_epoch
        running = False
        if not service.paused_for:
            running = await asyncio.to_thread(proxy_listening, LOCAL_HOST, service.settings.proxy_port)
        if epoch == service.listen_epoch:
            if running != service.proxy_running:
                log.info("proxy %s", "listening" if running else "not listening")
            service.proxy_running = running
        seen_listening = seen_listening or running or bool(service.paused_for)
        await asyncio.sleep(PROBE_INTERVAL_SECONDS if seen_listening else STARTUP_PROBE_SECONDS)


async def flush_repeats(journals):
    while True:
        await asyncio.sleep(FLUSH_SECONDS)
        for journal in journals:
            journal.flush()


async def watch_wifi(service):
    while True:
        ready = service.proxy_running and not service.paused_for
        if ready:
            try:
                await asyncio.to_thread(service.device.check_routes)
            except Exception:
                log.exception("wifi check failed; next check in %s s", WIFI_CHECK_SECONDS)
        await asyncio.sleep(WIFI_CHECK_SECONDS if ready else WIFI_FIRST_CHECK_SECONDS)


def charles_at_start():
    try:
        return charles_running()
    except OSError as error:
        log.warning("charles check failed at start: %s", error)
        return False


def settings_for_log(current):
    return replace(current, adb_path="(set)" if current.adb_path else "")


def proxy_modes(device_ports=(), wifi_addresses=()):
    return ["regular"] + ["regular@{0}".format(place) for place in [*device_ports, *wifi_addresses]]


def proxy_options(current, cert_dir, listening=True, device_ports=()):
    from mitmproxy import options
    return options.Options(listen_host=LOCAL_HOST, listen_port=current.proxy_port, confdir=cert_dir,
                           ssl_insecure=not current.verify_upstream, websocket=True, server=listening,
                           mode=proxy_modes(device_ports))


def create_master(current, cert_dir, listening=True, device_ports=()):
    from mitmproxy.tools.dump import DumpMaster
    master = DumpMaster(proxy_options(current, cert_dir, listening, device_ports), with_termlog=False,
                        with_dumper=False)
    master.options.update(stream_large_bodies=str(MAX_FILE_BYTES))
    return master


def port_free(port):
    return port_problem(LOCAL_HOST, port) is None


async def close_proxy_ports(master):
    try:
        master.options.update(server=False)
        await asyncio.wait_for(master.addons.get("proxyserver").servers.update([]), CLOSE_PORTS_SECONDS)
    except Exception:
        log.exception("proxy ports not closed; they are freed when the engine exits")


async def serve(current, data_dir, parent_pid):
    cert_dir = paths.ensure(os.path.join(data_dir, "certs"))
    store = FlowStore(os.path.join(data_dir, "flows.db"), current.max_flows)
    rules = RuleSet(data_dir)
    ports = DevicePorts(data_dir, current.proxy_port, current.api_port, port_free)
    for busy, moved in ports.check_free():
        log.warning("device port %s is busy, the device moves to port %s: run device_proxy enable for it again",
                    busy, moved)
    service = ProxyService(store, current, data_dir, cert_dir, rules, ports)
    if current.yield_to_charles and charles_at_start():
        service.paused_for = PAUSED_FOR
    master = create_master(current, cert_dir, listening=not service.paused_for, device_ports=ports.ports())
    master.addons.add(OwnPortsGuard(current.proxy_port, current.api_port, ports.ports))
    routes = WifiRoutes(data_dir)
    master.addons.add(WifiGuard(routes, Throttle()))
    streams = StreamHost()
    await streams.start()
    speeds = SpeedLimits()
    install_speed_limits(speeds)
    install_body_cutting()
    events = EventStreams()
    flow_log = FlowLog()
    noise = ProxyNoise()
    noise.attach()
    recorder = Recorder(store, current.max_body_bytes, flow_log, ports.device_of_client)
    network = DeviceNetwork(speeds, ports.device_of_client, ports.port_of, recorder.unanswered)
    master.addons.add(network)
    master.addons.add(Rewriter(rules, streams, speeds, events, ports.device_of_client))
    master.addons.add(recorder)
    service.injector = WebSocketInjector(master, recorder)
    service.streams = StreamLookup(streams, recorder)
    service.speeds = speeds
    service.events = events
    service.network = network
    loop = asyncio.get_running_loop()
    service.device.ports = DeviceListeners(
        ports, lambda device_ports: master.options.update(mode=proxy_modes(device_ports, routes.addresses())),
        lambda port: proxy_listening(LOCAL_HOST, port), lambda: bool(service.paused_for), loop)
    service.wifi = service.device.wifi = WifiLink(routes, Firewall(data_dir), PcNetwork(), service.device.ports.publish,
                                                  proxy_listening)

    def shutdown():
        loop.call_soon_threadsafe(master.shutdown)

    token = secrets.token_hex(16)
    context = {"service": service, "token": token, "shutdown": shutdown, "pins": MonitorPins(data_dir),
               "claude_env": integration.detect(use_cli=False)}
    server = make_app(context).listen(current.api_port, address=LOCAL_HOST, xheaders=False)
    runtime_path = write_runtime(data_dir, {"token": token, "pid": os.getpid(), "started": time.time()})
    watchdog = Watchdog(data_dir)
    watchdog.start()
    if parent_pid:
        watch_parent(parent_pid, shutdown)
    prober = asyncio.ensure_future(probe_proxy(service))
    wifi_watcher = asyncio.ensure_future(watch_wifi(service))
    background = [asyncio.ensure_future(watchdog.run()), asyncio.ensure_future(flush_repeats((flow_log, noise)))]
    yielder = None
    if current.yield_to_charles:
        watcher = CharlesYield(service, lambda on: master.options.update(server=on),
                               lambda: proxy_listening(LOCAL_HOST, current.proxy_port))
        service.charles = watcher
        yielder = asyncio.ensure_future(watcher.run())
    log.info("api on %s:%s, proxy on %s:%s, device ports %s", LOCAL_HOST, current.api_port, LOCAL_HOST,
             current.proxy_port, ", ".join(str(port) for port in ports.ports()) or "none")
    try:
        await master.run()
    finally:
        prober.cancel()
        wifi_watcher.cancel()
        for task in background:
            task.cancel()
        if yielder is not None:
            yielder.cancel()
        server.stop()
        await close_proxy_ports(master)
        streams.stop()
        store.close()
        for journal in (flow_log, noise):
            journal.flush(everything=True)
        watchdog.stop()
        if os.path.exists(runtime_path):
            os.remove(runtime_path)
        log.info("engine stopped after %s s", int(time.time() - service.started_at))


def main(argv=None):
    parser = argparse.ArgumentParser(prog="agentproxy-engine")
    parser.add_argument("--parent-pid", type=int, default=0)
    args = parser.parse_args(argv)
    data_dir = paths.data_dir()
    try:
        paths.ensure(data_dir)
    except OSError as error:
        sys.stderr.write("data dir unavailable: {0}\n".format(error))
        return EXIT_DATA_DIR
    logs.setup(data_dir)
    calls.setup(data_dir)
    warnings.filterwarnings("ignore", module=r"OpenSSL\.crypto")
    import mitmproxy.version
    log.info("AgentProxy engine %s starting: pid %s, python %s, mitmproxy %s, %s, user %s, data %s", VERSION, os.getpid(),
             platform.python_version(), mitmproxy.version.VERSION, platform.platform(),
             os.environ.get("USERNAME", "?"), data_dir)
    current, problems = settings_module.load(data_dir)
    for problem in problems:
        log.warning("settings: %s", problem)
    log.info("settings: %s", settings_for_log(current))
    for name, port in (("proxy", current.proxy_port), ("api", current.api_port)):
        problem = port_problem(LOCAL_HOST, port)
        if problem:
            log.error("PORT BUSY: %s port %s:%s is in use (%s); change it in settings.json or close the program "
                      "holding it", name, LOCAL_HOST, port, problem)
            return EXIT_PORT_BUSY
    report_previous_run(data_dir)
    try:
        asyncio.run(serve(current, data_dir, args.parent_pid))
    except SystemExit as stop:
        if stop.code in (None, 0):
            return EXIT_OK
        if port_problem(LOCAL_HOST, current.proxy_port):
            log.error("PORT BUSY: proxy port %s:%s was taken while starting", LOCAL_HOST, current.proxy_port)
            return EXIT_PORT_BUSY
        log.critical("CRASH: mitmproxy stopped on startup errors (exit %s), see the errors above", stop.code)
        return EXIT_CRASH
    except Exception:
        log.critical("CRASH: engine failed", exc_info=True)
        return EXIT_CRASH
    return EXIT_OK
