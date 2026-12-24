import http.client
import json
import os
import socket
import time

import pytest

from test_device_ports_e2e import FIRST, SECOND, device_engine, enable, fetch, flows, through
from test_engine_e2e import (api_get, api_post, no_proxy_bypass, start_server,
                             start_websocket_echo, wait_until)
from test_rules_e2e import add_rule
from test_streams_e2e import client_frame, connect_websocket, read_frame

OFFLINE_ERROR = "device_network: the device is offline"
SILENT_ERROR = "device_network: the device network is silent"


def network(engine, state, serial=FIRST, **fields):
    code, answer = api_post(engine["api_port"], "/api/device/network", dict(fields, state=state, serial=serial))
    assert code == 200, answer
    return answer


def states(engine):
    return {serial: entry["state"]
            for serial, entry in api_get(engine["api_port"], "/api/status")[1]["device_network"].items()}


def target_url(path="/v1/items"):
    return "http://127.0.0.1:{0}{1}".format(start_server().server_port, path)


def is_broken(port, url):
    try:
        fetch(port, url)
    except (OSError, http.client.HTTPException):
        return True
    return False


def is_closed(sock):
    try:
        return sock.recv(100) == b""
    except ConnectionError:
        return True


def connect(port, target):
    sock = socket.create_connection(("127.0.0.1", port), timeout=10)
    sock.sendall("CONNECT {0} HTTP/1.1\r\nHost: {0}\r\n\r\n".format(target).encode())
    return sock


def test_offline_closes_new_requests_of_one_device_only(device_engine):
    engine = device_engine
    first, second = enable(engine, FIRST), enable(engine, SECOND)
    url = target_url()
    rule = add_rule(engine, action="respond", path="/v1/items", body="mock", times=1)
    answer = network(engine, "offline")
    assert (answer["previous"], answer["state"]) == ("online", "offline")
    assert states(engine) == {FIRST: "offline"}
    assert is_broken(first, url)
    with connect(first, "api.example.com:443") as sock:
        assert is_closed(sock)
    assert fetch(second, url) == (200, b"mock")
    assert fetch(engine["proxy_port"], url)[0] == 201
    failed = {flow["method"]: flow for flow in flows(engine, "?device=" + FIRST)}
    assert set(failed) == {"GET", "CONNECT"}
    assert all(flow["error"].startswith(OFFLINE_ERROR) for flow in failed.values())
    assert failed["CONNECT"]["host"] == "api.example.com" and failed["GET"]["rules"] == []
    assert [flow["device"] for flow in flows(engine, "?rule=" + rule)] == [SECOND]
    network(engine, "online")
    assert states(engine) == {} and fetch(first, url)[0] == 201


def test_offline_breaks_open_connections_of_one_device_only(device_engine):
    engine = device_engine
    first, second = enable(engine, FIRST), enable(engine, SECOND)
    target = start_websocket_echo()
    sockets = [connect_websocket(through(engine, port), target) for port in (first, second)]
    assert network(engine, "offline")["open_connections"] == 1
    assert is_closed(sockets[0])
    sockets[1].sendall(client_frame(1, b"still here"))
    assert read_frame(sockets[1])[1].endswith(b"still here")
    assert wait_until(lambda: [flow["open"] for flow in flows(engine, "?kind=websocket&device=" + FIRST)] == [False], 10)
    assert flows(engine, "?kind=websocket&device=" + FIRST)[0]["error"].startswith(OFFLINE_ERROR)
    assert flows(engine, "?kind=websocket&device=" + SECOND)[0]["open"] is True
    for sock in sockets:
        sock.close()


def test_silent_freezes_an_open_connection_and_online_lets_it_go_on(device_engine):
    engine = device_engine
    first = enable(engine, FIRST)
    sock = connect_websocket(through(engine, first), start_websocket_echo())
    network(engine, "silent")
    sock.sendall(client_frame(1, b"held"))
    sock.settimeout(1.5)
    with pytest.raises(TimeoutError):
        sock.recv(100)
    network(engine, "online")
    sock.settimeout(10)
    assert read_frame(sock)[1].endswith(b"held")
    sock.close()


def test_silent_gives_new_requests_no_answer_and_history_tells_why(device_engine):
    engine = device_engine
    first, second = enable(engine, FIRST), enable(engine, SECOND)
    url = target_url()
    network(engine, "silent")
    secure = connect(first, "api.example.com:443")
    plain = socket.create_connection(("127.0.0.1", first), timeout=10)
    plain.sendall("GET {0}?a=1 HTTP/1.1\r\nHost: x\r\n\r\n".format(url).encode())
    for sock in (secure, plain):
        sock.settimeout(1)
        with pytest.raises(TimeoutError):
            sock.recv(100)
        sock.close()
    assert fetch(second, url)[0] == 201
    assert wait_until(lambda: len(flows(engine, "?device=" + FIRST)) == 2, 10)
    failed = {flow["method"]: flow for flow in flows(engine, "?device=" + FIRST)}
    assert all(flow["error"].startswith(SILENT_ERROR) and flow["duration_ms"] >= 900 for flow in failed.values())
    assert failed["CONNECT"]["host"] == "api.example.com" and failed["GET"]["url"] == url + "?a=1"
    network(engine, "online")
    time.sleep(0.5)
    assert len(flows(engine, "?device=" + FIRST)) == 2


def test_request_waiting_in_silence_is_answered_after_the_duration(device_engine):
    engine = device_engine
    first = enable(engine, FIRST)
    url = target_url()
    answer = network(engine, "silent", duration_s=2)
    assert answer["duration_s"] == 2
    started = time.monotonic()
    assert fetch(first, url)[0] == 201
    assert 1 <= time.monotonic() - started < 8
    assert states(engine) == {}


def test_upload_abandoned_in_silence_never_reaches_the_server(device_engine):
    engine = device_engine
    first = enable(engine, FIRST)
    url = target_url("/upload")
    network(engine, "silent")
    size = 3_000_000
    with socket.create_connection(("127.0.0.1", first), timeout=10) as sock:
        sock.sendall("POST {0} HTTP/1.1\r\nHost: x\r\nContent-Length: {1}\r\n\r\n".format(url, size).encode() + b"x" * size)
        time.sleep(0.5)
    assert wait_until(lambda: len(flows(engine, "?device=" + FIRST)) == 1, 10)
    network(engine, "online")
    time.sleep(0.5)
    uploads = flows(engine, "?device=" + FIRST)
    assert [(flow["method"], flow["status"]) for flow in uploads] == [("POST", None)]
    assert uploads[0]["error"].startswith(SILENT_ERROR)


def test_upload_held_in_silence_goes_on_whole_after_online(device_engine):
    engine = device_engine
    first = enable(engine, FIRST)
    network(engine, "silent", duration_s=1)
    connection = http.client.HTTPConnection("127.0.0.1", first, timeout=20)
    connection.request("POST", target_url("/upload"), body=b"x" * 3_000_000)
    answer = connection.getresponse()
    assert answer.status == 201 and len(json.loads(answer.read())["echo"]) == 3_000_000
    connection.close()
    assert flows(engine, "?device=" + FIRST)[0]["error"] is None


def test_answer_that_came_in_silence_is_marked_in_history(device_engine):
    engine = device_engine
    first = enable(engine, FIRST)
    url = target_url()
    add_rule(engine, action="delay", path="/v1/items", delay_ms=1500, times=1)
    with socket.create_connection(("127.0.0.1", first), timeout=10) as sock:
        sock.sendall("GET {0} HTTP/1.1\r\nHost: x\r\n\r\n".format(url).encode())
        time.sleep(0.5)
        assert network(engine, "silent")["open_connections"] == 1
        assert wait_until(lambda: flows(engine, "?device=" + FIRST), 10)
        answered = flows(engine, "?device=" + FIRST)[0]
        assert answered["status"] == 201 and "the answer came while" in answered["error"]
        network(engine, "online")
        assert b" 201 " in sock.recv(100)


def test_idle_device_has_no_open_connections(device_engine):
    engine = device_engine
    enable(engine, FIRST)
    assert {network(engine, state)["open_connections"] for state in ("offline", "silent") * 3} == {0}


def test_silent_then_offline_closes_the_held_connection(device_engine):
    engine = device_engine
    first = enable(engine, FIRST)
    network(engine, "silent")
    with connect(first, "api.example.com:443") as sock:
        time.sleep(0.5)
        network(engine, "offline")
        assert is_closed(sock)


def test_device_proxy_puts_the_network_back(device_engine):
    engine = device_engine
    first = enable(engine, FIRST)
    enable(engine, SECOND)
    for action in ("disable", "enable"):
        enable(engine, FIRST)
        network(engine, "offline")
        network(engine, "silent", SECOND)
        way = {"via": "usb"} if action == "enable" else {}
        assert api_post(engine["api_port"], "/api/device", {"action": action, "serial": FIRST, **way})[0] == 200
        assert states(engine) == {SECOND: "silent"}
    assert first == enable(engine, FIRST)


def test_no_internet_reconnects_wifi_with_checks_closed(device_engine):
    engine = device_engine
    first = enable(engine, FIRST)
    answer = network(engine, "no_internet", duration_s=60)
    assert answer["wifi"] == "not_validated" and states(engine) == {FIRST: "no_internet"}
    with open(os.path.join(os.path.dirname(engine["adb_path"]), "adb-state.json")) as stream:
        assert json.load(stream)["wifi"] == ["disable", "enable"]
    assert is_broken(first, target_url())
    code, checked = api_get(engine["api_port"], "/api/connection?serial=" + FIRST)
    assert checked["verdict"] == "network_simulated" and "no_internet" in checked["hints"][0]
    assert checked["device_network"][FIRST]["seconds_left"] <= 60 and checked["failures"] == []


def test_device_outside_the_proxy_is_refused(device_engine):
    engine = device_engine
    code, answer = api_post(engine["api_port"], "/api/device/network", {"state": "offline", "serial": FIRST})
    assert code == 400 and "does not go through AgentProxy" in answer["error"]
    assert network(engine, "online")["previous"] == "online"
