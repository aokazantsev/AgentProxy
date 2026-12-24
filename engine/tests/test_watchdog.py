import asyncio
import json
import logging
import os
import subprocess
import sys
import time

from agentproxy import watchdog
from agentproxy.watchdog import RUNTIME_FILE, STACK_FILE, Watchdog, describe_stack, loop_was_idle, report_previous_run
from test_engine_e2e import api_get, launch, start_engine, wait_until

STUCK = (
    "Timeout (0:00:07)!\n"
    "Thread 0x00000001 (most recent call first):\n"
    "  File \"C:\\Users\\someone\\lib\\threading.py\", line 10 in wait\n"
    "\n"
    "Thread 0x00000002 (most recent call first):\n"
    "  File \"C:\\Users\\someone\\agentproxy\\rules.py\", line 77 in matches\n"
    "  File \"C:\\Users\\someone\\Lib\\asyncio\\base_events.py\", line 640 in run_forever\n")
IDLE = STUCK.replace("agentproxy\\rules.py\", line 77 in matches", "asyncio\\windows_events.py\", line 7 in _poll")


def journal(engine):
    with open(os.path.join(engine["data_dir"], "engine.log"), encoding="utf-8") as stream:
        return stream.read()


def test_stack_names_the_event_loop_first_and_hides_the_user_folder():
    text = describe_stack(STUCK)
    assert text.splitlines()[0] == "  event loop: agentproxy/rules.py:77 matches < asyncio/base_events.py:640 run_forever"
    assert "someone" not in text


def test_idle_loop_means_the_pc_slept():
    assert loop_was_idle(IDLE) and not loop_was_idle(STUCK) and not loop_was_idle("")


def test_native_crash_is_named_before_the_threads():
    text = describe_stack("Windows fatal exception: access violation\n\n" + STUCK)
    assert text.splitlines()[0].startswith("  Windows fatal exception: access violation")


def stall(tmp_path, block):
    async def scenario():
        guard = Watchdog(str(tmp_path), beat=0.1, stall=0.5)
        guard.start()
        task = asyncio.ensure_future(guard.run())
        await asyncio.sleep(0.05)
        block()
        await asyncio.sleep(0.3)
        task.cancel()
        guard.stop()
    asyncio.run(scenario())


def busy_place():
    deadline = time.monotonic() + 1.5
    while time.monotonic() < deadline:
        time.sleep(0.01)


def test_stuck_loop_is_reported_with_the_place(tmp_path, caplog):
    with caplog.at_level(logging.WARNING, logger="agentproxy.watchdog"):
        stall(tmp_path, busy_place)
    text = caplog.text
    assert "engine was stuck for" in text and "busy_place" in text
    assert not os.path.exists(tmp_path / STACK_FILE)


def test_short_pause_is_not_reported(tmp_path, caplog):
    with caplog.at_level(logging.WARNING, logger="agentproxy.watchdog"):
        stall(tmp_path, lambda: time.sleep(0.2))
    assert caplog.text == ""


def test_handled_exception_of_the_past_is_forgotten(tmp_path):
    guard = Watchdog(str(tmp_path))
    guard.start()
    try:
        guard._file.write(b"Windows fatal exception: access violation\n")
        guard._arm()
        assert (tmp_path / STACK_FILE).read_bytes() == b""
    finally:
        guard.stop()


def test_idle_loop_keeps_the_stack_of_other_threads(tmp_path, caplog):
    guard = Watchdog(str(tmp_path))
    guard._take = lambda: IDLE
    guard._report(9)
    assert "did not run for 9 s" in caplog.text and "threading.py:10 wait" in caplog.text


def test_unwritable_stack_file_does_not_stop_the_engine(tmp_path, caplog):
    guard = Watchdog(str(tmp_path / "absent"))
    guard.start()
    guard._arm()
    guard.stop()
    assert "not opened" in caplog.text


def test_previous_run_is_silent_after_a_clean_stop(tmp_path, caplog):
    report_previous_run(str(tmp_path))
    assert caplog.text == ""


def test_previous_run_with_foreign_content_is_still_reported(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    (tmp_path / RUNTIME_FILE).write_text(json.dumps(["x"]), encoding="utf-8")
    report_previous_run(str(tmp_path))
    assert "pid ?, started ?" in caplog.text


def test_previous_run_brings_the_stack_it_left(tmp_path, caplog):
    (tmp_path / RUNTIME_FILE).write_text(json.dumps({"token": "t0ken", "pid": 5, "started": 1.0}), encoding="utf-8")
    (tmp_path / STACK_FILE).write_text(STUCK, encoding="utf-8")
    report_previous_run(str(tmp_path))
    assert "pid 5" in caplog.text and "rules.py:77 matches" in caplog.text and "t0ken" not in caplog.text


def test_killed_engine_is_named_by_the_next_start(start_engine):
    engine = start_engine()
    assert "starting: pid {0},".format(engine["process"].pid) in journal(engine)
    engine["process"].kill()
    engine["process"].wait(10)
    again = launch(engine["data_dir"])
    try:
        assert wait_until(lambda: "previous run did not stop cleanly (pid {0},".format(engine["process"].pid)
                          in journal(engine), 20)
    finally:
        again.kill()
        again.wait(10)


def test_clean_stop_leaves_no_trace_for_the_next_start(start_engine):
    engine = start_engine()
    with open(os.path.join(engine["data_dir"], RUNTIME_FILE), encoding="utf-8") as stream:
        token = json.load(stream)["token"]
    import http.client
    connection = http.client.HTTPConnection("127.0.0.1", engine["api_port"], timeout=10)
    connection.request("POST", "/api/shutdown", headers={"X-AgentProxy-Token": token})
    assert connection.getresponse().status == 200
    assert engine["process"].wait(20) == 0
    assert not os.path.exists(os.path.join(engine["data_dir"], STACK_FILE))
    assert not os.path.exists(os.path.join(engine["data_dir"], RUNTIME_FILE))


def test_native_crash_leaves_its_stack_for_the_next_start(tmp_path):
    code = ("import sys,faulthandler; sys.path.insert(0, {0!r}); from agentproxy.watchdog import Watchdog; "
            "Watchdog({1!r}).start(); faulthandler._sigsegv()").format(
                os.path.dirname(os.path.dirname(watchdog.__file__)), str(tmp_path))
    result = subprocess.run([sys.executable, "-I", "-c", code], timeout=60, capture_output=True)
    assert result.returncode != 0
    text = (tmp_path / STACK_FILE).read_text(encoding="utf-8", errors="replace")
    assert describe_stack(text).startswith("  Fatal Python error: Segmentation fault")
