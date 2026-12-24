import asyncio
import faulthandler
import json
import logging
import os
import re
import time

log = logging.getLogger("agentproxy.watchdog")

STACK_FILE = "engine-stack.txt"
RUNTIME_FILE = "engine-runtime.json"
BEAT_SECONDS = 2
STALL_SECONDS = 5
MAX_STACK_BYTES = 256 * 1024
MAX_THREADS = 8
MAX_FRAMES = 14
FRAME = re.compile(r'^  File "(.*)", line (\d+) in (.*)$')
LOOP_FRAMES = ("run_forever", "_run_once")
IDLE_FRAMES = ("_poll", "select")


def _place(path):
    return "/".join(re.split(r"[\\/]", path)[-2:])


def _threads(text):
    threads = [("", [])]
    for line in text.splitlines():
        frame = FRAME.match(line)
        if frame:
            threads[-1][1].append((_place(frame.group(1)), frame.group(2), frame.group(3)))
        elif line.startswith(("Thread ", "Current thread ")):
            threads.append(("", []))
        elif line.startswith(("Windows fatal exception", "Fatal Python error")):
            threads.append((line[:80], []))
    return [thread for thread in threads if thread[0] or thread[1]]


def _is_loop(frames):
    return any(name in LOOP_FRAMES for _, _, name in frames)


def describe_stack(text):
    threads = sorted(_threads(text)[:200], key=lambda thread: not (thread[0] or _is_loop(thread[1])))
    lines = []
    for title, frames in threads[:MAX_THREADS]:
        calls = " < ".join("{0}:{1} {2}".format(*frame) for frame in frames[:MAX_FRAMES])
        name = title or ("event loop" if _is_loop(frames) else "thread")
        lines.append("  {0}: {1}".format(name, calls or "no Python frames"))
    return "\n".join(lines)


def loop_was_idle(text):
    loops = [frames for _, frames in _threads(text) if _is_loop(frames)]
    return bool(loops) and all(frames[0][2] in IDLE_FRAMES for frames in loops)


def report_previous_run(data_dir):
    try:
        with open(os.path.join(data_dir, RUNTIME_FILE), encoding="utf-8") as stream:
            previous = json.load(stream)
    except (OSError, ValueError):
        return
    previous = previous if isinstance(previous, dict) else {}
    pid, started = previous.get("pid"), previous.get("started")
    when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(started)) if isinstance(started, (int, float)) else "?"
    try:
        with open(os.path.join(data_dir, STACK_FILE), encoding="utf-8", errors="replace") as stream:
            stack = describe_stack(stream.read(MAX_STACK_BYTES))
    except OSError:
        stack = ""
    log.log(logging.WARNING if stack else logging.INFO,
            "previous run did not stop cleanly (pid %s, started %s): Windows ended the session, it was killed or crashed "
            "outside Python; its exit code is in the tray journal%s", pid if isinstance(pid, int) else "?", when,
            "\nstack it left:\n" + stack if stack else "")


class Watchdog:
    def __init__(self, data_dir, beat=BEAT_SECONDS, stall=STALL_SECONDS):
        self.path = os.path.join(data_dir, STACK_FILE)
        self.beat = beat
        self.stall = stall
        self._file = None

    def start(self):
        try:
            self._file = open(self.path, "w+b", buffering=0)
        except OSError as error:
            log.warning("no stack traces of a stuck engine: %s not opened: %s", STACK_FILE, error.strerror)
            return
        faulthandler.enable(file=self._file, all_threads=True)

    async def run(self):
        while True:
            started = time.monotonic()
            self._arm()
            await asyncio.sleep(self.beat)
            late = time.monotonic() - started - self.beat
            if late >= self.stall:
                self._report(late)

    def _arm(self):
        if self._file is not None:
            faulthandler.cancel_dump_traceback_later()
            if self._file.tell():
                self._empty()
            faulthandler.dump_traceback_later(self.beat + self.stall, file=self._file)

    def _report(self, late):
        text = self._take()
        if loop_was_idle(text) or not text:
            log.warning("engine did not run for %d s: the PC slept or the process was frozen from outside%s", late,
                        ", or one of these threads held it:\n" + describe_stack(text) if text else "")
            return
        log.warning("engine was stuck for %d s and answered nobody; where it was:\n%s", late, describe_stack(text))

    def _take(self):
        if self._file is None:
            return ""
        faulthandler.cancel_dump_traceback_later()
        self._file.seek(0)
        text = self._file.read(MAX_STACK_BYTES).decode("utf-8", "replace")
        self._empty()
        return text

    def _empty(self):
        self._file.seek(0)
        self._file.truncate()

    def stop(self):
        faulthandler.cancel_dump_traceback_later()
        if self._file is None:
            return
        faulthandler.disable()
        self._file.close()
        self._file = None
        try:
            os.remove(self.path)
        except OSError as error:
            log.warning("%s not removed: %s", STACK_FILE, error.strerror)
