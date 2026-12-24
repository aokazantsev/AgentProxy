import asyncio
import collections
import datetime
import logging
import logging.handlers
import os
import re
import time

from .device import VIAS
from .logs import DATE_FORMAT, FORMAT
from .service import TOOLS, ToolError, call_tool

log = logging.getLogger("agentproxy.calls")
log.propagate = False

FILE_NAME = "calls.log"
MAX_BYTES = 1024 * 1024
BACKUPS = 2
MCP = "mcp"
HTTP = "http"
OWN_CLIENT = "agentproxy-cli"
SILENT_CLIENTS = (None, "mozilla", OWN_CLIENT)
CLIENT = re.compile(r"([A-Za-z][A-Za-z0-9_-]{0,30})(?:/|\s|$)")
LINE = re.compile(r"^(\d{4}-\d\d-\d\d) \d\d:\d\d:\d\d  \w+ +agentproxy\.calls: (\S+) (mcp|http) (\S+) (\w+)(?: \d+ ms)?(.*)$")
SCHEMAS = {tool["name"]: tool["inputSchema"].get("properties", {}) for tool in TOOLS}
CONNECT = "connect"
MONITOR = "monitor"
GENERIC_CLIENTS = ("node", "python", "python-httpx")
_connected_as = {}


def setup(directory):
    _connected_as.clear()
    for handler in list(log.handlers):
        log.removeHandler(handler)
        handler.close()
    try:
        handler = logging.handlers.RotatingFileHandler(os.path.join(directory, FILE_NAME), maxBytes=MAX_BYTES,
                                                       backupCount=BACKUPS, encoding="utf-8", errors="backslashreplace")
    except OSError as error:
        log.addHandler(logging.NullHandler())
        logging.getLogger("agentproxy.engine").warning("tool calls are not journaled: %s not opened: %s", FILE_NAME,
                                                       error.strerror)
        return
    handler.setFormatter(logging.Formatter(FORMAT, DATE_FORMAT))
    log.addHandler(handler)
    log.setLevel(logging.INFO)


def client_name(text):
    if isinstance(text, str) and "powershell/" in text.lower():
        return "powershell"
    match = CLIENT.match(text) if isinstance(text, str) else None
    return match.group(1).lower() if match else None


def details(name, arguments, result=None):
    schema = SCHEMAS.get(name, {})
    known = sorted(field for field in arguments if field in schema)
    values = ["{0}={1}".format(field, arguments[field]) for field in known
              if isinstance(arguments[field], str) and arguments[field] in schema[field].get("enum", ())]
    if isinstance(result, dict) and "via" not in arguments and name == "device_proxy" and result.get("via") in VIAS:
        values.append("via=" + result["via"])
    text = " fields:" + ",".join(known) if known else ""
    return text + (" values:" + ",".join(values) if values else "")


def write(client, way, name, outcome, milliseconds=None, extra=""):
    log.info("%s %s %s %s%s%s", client or "unknown", way, name, outcome,
             "" if milliseconds is None else " {0} ms".format(milliseconds), extra)


def mcp_client(user_agent):
    client = client_name(user_agent)
    return _connected_as.get(client, client)


async def tracked_call(service, name, arguments, way, user_agent):
    client = mcp_client(user_agent) if way == MCP else client_name(user_agent)
    silent = way == HTTP and client in SILENT_CLIENTS
    shown = name if isinstance(name, str) and name in SCHEMAS else "unknown"
    started = time.monotonic()
    outcome, result = "failed", None
    try:
        result = await call_tool(service, name, arguments)
        outcome = "ok"
        return result
    except ToolError:
        outcome = "refused"
        raise
    except asyncio.CancelledError:
        outcome = "cancelled"
        raise
    finally:
        if not silent:
            write(client, way, shown, outcome, int(1000 * (time.monotonic() - started)),
                  details(shown, arguments or {}, result))


def connected(client_info, user_agent):
    name = client_name(client_info.get("name")) if isinstance(client_info, dict) else None
    agent = client_name(user_agent)
    if agent in GENERIC_CLIENTS:
        _connected_as[agent] = name or agent
    write(mcp_client(user_agent), MCP, CONNECT, "ok", extra=" client:" + name if name else "")


def monitor_opened():
    write("browser", HTTP, MONITOR, "ok")


def _lines(directory):
    for number in range(BACKUPS, -1, -1):
        path = os.path.join(directory, FILE_NAME + (".{0}".format(number) if number else ""))
        try:
            with open(path, encoding="utf-8", errors="replace") as stream:
                yield from stream
        except OSError:
            continue


def _part(extra, label):
    match = re.search(r"(?:^| ){0}:(\S+)".format(label), extra)
    return match.group(1).split(",") if match else []


def summary(directory, days, today=None):
    first = ((today or datetime.date.today()) - datetime.timedelta(days=days - 1)).isoformat()
    oldest = None
    opened = collections.Counter()
    tools, clients, fields, values = {}, collections.defaultdict(collections.Counter), {}, collections.Counter()
    for line in _lines(directory):
        match = LINE.match(line.rstrip("\n"))
        if not match:
            continue
        day, client, way, name, outcome, extra = match.groups()
        oldest = oldest or day
        if day < first:
            continue
        clients[client][name] += 1
        if name in (CONNECT, MONITOR):
            opened[name] += 1
            continue
        tool = tools.setdefault(name, collections.Counter())
        tool["calls"] += 1
        tool[way] += 1
        if outcome != "ok":
            tool[outcome] += 1
        tool["last_day"] = day
        for field in _part(extra, "fields"):
            fields.setdefault(name, collections.Counter())[field] += 1
        for value in _part(extra, "values"):
            values[name + " " + value] += 1
    short = {} if oldest and oldest <= first else {
        "warning": "calls.log covers only a part of the {0} days asked for: it starts on {1}. unused_* says nothing about "
                   "the days before that".format(days, oldest) if oldest else "calls.log has no calls yet: unused_* means nothing"}
    return {
        **short, "from": first, "journal_since": oldest,
        "note": "only what a call named itself: a default value left out of the call counts as unused "
                "(except via of device_proxy: it is taken from the answer)",
        "tools": {name: dict(tool) for name, tool in sorted(tools.items(), key=lambda item: -item[1]["calls"])},
        "agent_sessions": opened[CONNECT], "monitor_opened": opened[MONITOR],
        "clients": {name: dict(counts) for name, counts in sorted(clients.items())},
        "values": dict(values.most_common()),
        "fields": {name: dict(counts.most_common()) for name, counts in sorted(fields.items())},
        "unused_tools": sorted(set(SCHEMAS) - set(tools)),
        "unused_fields": {name: missing for name, schema in SCHEMAS.items() if name in tools
                          for missing in [sorted(set(schema) - set(fields.get(name, ())))] if missing},
        "unused_values": {name + " " + field: missing for name, schema in SCHEMAS.items() if name in tools
                          for field, part in schema.items() if "enum" in part
                          for missing in [[item for item in part["enum"]
                                           if not values["{0} {1}={2}".format(name, field, item)]]] if missing},
    }
