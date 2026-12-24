import asyncio
import datetime
import json
import os
import urllib.request

import pytest

from agentproxy import calls, mcp
from agentproxy.service import ProxyService, ToolError
from test_cli import cli_env, run_cli
from test_engine_e2e import api_get, api_post, engine, start_engine, wait_until

SERIAL = "SERIAL12345"
SECRETS = (SERIAL, "secret.example.com", "/private/path", "top-secret-body", "192.168.77.5")


@pytest.fixture
def journal(tmp_path):
    calls.setup(str(tmp_path))
    yield tmp_path / calls.FILE_NAME
    for handler in list(calls.log.handlers):
        calls.log.removeHandler(handler)
        handler.close()


def service(tmp_path):
    return ProxyService(None, None, str(tmp_path), str(tmp_path), None)


def lines(path):
    return [line.split("agentproxy.calls: ")[1] for line in path.read_text(encoding="utf-8").splitlines()]


def test_client_name_keeps_only_the_program():
    assert calls.client_name("claude-code/2.1 (cli)") == "claude-code"
    assert calls.client_name("Mozilla/5.0 (X)") == "mozilla"
    for foreign in (None, "", "192.168.77.5", "мир", 5, "x" * 60):
        assert calls.client_name(foreign) is None


def test_powershell_is_not_taken_for_a_browser():
    assert calls.client_name("Mozilla/5.0 (Windows NT; Windows NT 10.0; ru-RU) WindowsPowerShell/5.1") == "powershell"


def test_unwritable_journal_does_not_stop_the_engine(tmp_path, caplog):
    (tmp_path / calls.FILE_NAME).mkdir()
    calls.setup(str(tmp_path))
    try:
        calls.monitor_opened()
    finally:
        calls.log.handlers.clear()
    assert "tool calls are not journaled" in caplog.text


def test_tool_name_of_a_wrong_type_is_refused_as_before(journal, tmp_path):
    with pytest.raises(ToolError):
        asyncio.run(calls.tracked_call(service(tmp_path), "nope", {}, calls.MCP, None))
    answer = asyncio.run(mcp.handle_message(service(tmp_path), {
        "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": ["x"], "arguments": {}}}))
    assert "internal error" not in json.dumps(answer)


def test_details_name_fields_and_only_enum_values():
    text = calls.details("add_rule", {"action": "respond", "host": "secret.example.com", "body": "top-secret-body",
                                      "invented": "x"})
    assert text == " fields:action,body,host values:action=respond"


def test_device_way_is_taken_from_the_answer():
    text = calls.details("device_proxy", {"action": "enable", "serial": SERIAL}, {"via": "wifi", "serial": SERIAL})
    assert text == " fields:action,serial values:action=enable,via=wifi"


def test_tool_calls_of_both_ways_are_journaled(journal, tmp_path):
    tool = service(tmp_path)
    asyncio.run(calls.tracked_call(tool, "read_log", {"source": "engine", "contains": "secret.example.com"},
                                   calls.MCP, "claude-code/2.1"))
    with pytest.raises(ToolError):
        asyncio.run(calls.tracked_call(tool, "read_log", {"source": "nope"}, calls.HTTP, "curl/8.0"))
    with pytest.raises(ToolError):
        asyncio.run(calls.tracked_call(tool, "secret.example.com", {}, calls.MCP, None))
    found = lines(journal)
    assert found[0].startswith("claude-code mcp read_log ok ") and found[0].endswith(
        " fields:contains,source values:source=engine")
    assert found[1].startswith("curl http read_log refused ") and found[1].endswith(" fields:source")
    assert found[2].startswith("unknown mcp unknown refused ")
    assert "secret" not in journal.read_text(encoding="utf-8")


def test_programs_of_our_own_are_not_agents(journal, tmp_path):
    for client in (None, "Mozilla/5.0", "agentproxy-cli/9.9"):
        asyncio.run(calls.tracked_call(service(tmp_path), "read_log", {}, calls.HTTP, client))
    assert journal.read_text(encoding="utf-8") == ""


def test_connected_agent_is_journaled(journal, tmp_path):
    asyncio.run(mcp.handle_message(service(tmp_path), {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "clientInfo": {"name": "opencode", "version": "2"}}}, "node"))
    calls.connected("broken", None)
    assert lines(journal) == ["opencode mcp connect ok client:opencode", "unknown mcp connect ok"]


def test_generic_client_is_named_by_its_connection(journal, tmp_path):
    proxy = service(tmp_path)
    call = lambda way, agent: asyncio.run(calls.tracked_call(proxy, "read_log", {}, way, agent))
    call(calls.MCP, "node")
    calls.connected({"name": "dsh-mcp-client"}, "node")
    call(calls.MCP, "node")
    call(calls.HTTP, "node")
    calls.connected({}, "node")
    call(calls.MCP, "node")
    calls.connected({"name": "other"}, "claude-code/2.1")
    call(calls.MCP, "claude-code/2.1")
    assert [line.split(" ")[:2] for line in lines(journal)] == [
        ["node", "mcp"], ["dsh-mcp-client", "mcp"], ["dsh-mcp-client", "mcp"], ["node", "http"],
        ["node", "mcp"], ["node", "mcp"],
        ["claude-code", "mcp"], ["claude-code", "mcp"]]


def write_calls(path, *rows):
    path.write_text("".join("{0} 10:00:00  INFO  agentproxy.calls: {1}\n".format(day, text) for day, text in rows),
                    encoding="utf-8")


def test_summary_counts_tools_agents_and_what_nobody_used(tmp_path):
    write_calls(tmp_path / "calls.log.1", ("2026-11-01", "curl http list_flows ok 2 ms fields:host"))
    write_calls(tmp_path / "calls.log",
                ("2026-12-20", "claude-code mcp add_rule ok 3 ms fields:action,host values:action=respond"),
                ("2026-12-21", "claude-code mcp add_rule refused 1 ms fields:action values:action=drop"),
                ("2026-12-21", "claude-code mcp connect ok client:claude-code"),
                ("2026-12-21", "browser http monitor ok"))
    answer = calls.summary(str(tmp_path), 30, datetime.date(2026, 12, 24))
    assert answer["journal_since"] == "2026-11-01" and answer["from"] == "2026-11-25"
    assert answer["tools"]["add_rule"] == {"calls": 2, "mcp": 2, "refused": 1, "last_day": "2026-12-21"}
    assert "list_flows" not in answer["tools"] and "list_flows" in answer["unused_tools"]
    assert "connect" not in answer["tools"] and "warning" not in answer
    assert answer["agent_sessions"] == 1 and answer["monitor_opened"] == 1
    assert answer["clients"] == {"browser": {"monitor": 1}, "claude-code": {"add_rule": 2, "connect": 1}}
    assert answer["values"] == {"add_rule action=respond": 1, "add_rule action=drop": 1}
    assert answer["fields"]["add_rule"] == {"action": 2, "host": 1}
    assert "times" in answer["unused_fields"]["add_rule"] and "host" not in answer["unused_fields"]["add_rule"]
    assert "cut" in answer["unused_values"]["add_rule action"]
    assert "respond" not in answer["unused_values"]["add_rule action"]


def test_summary_without_journal_says_so(tmp_path):
    answer = calls.summary(str(tmp_path), 30)
    assert answer["journal_since"] is None and answer["tools"] == {} and "no calls yet" in answer["warning"]


def test_summary_warns_when_the_journal_is_shorter_than_the_period(tmp_path):
    write_calls(tmp_path / "calls.log", ("2026-12-20", "curl http list_flows ok 2 ms"))
    today = datetime.date(2026, 12, 24)
    assert "starts on 2026-12-20" in calls.summary(str(tmp_path), 30, today)["warning"]
    assert "warning" not in calls.summary(str(tmp_path), 5, today)


def test_calls_command_prints_the_summary(cli_env):
    code, out, _ = run_cli(cli_env, "calls", "--days", "7")
    assert code == 0 and "unused_tools" in json.loads(out)
    assert run_cli(cli_env, "calls", "--days", "0")[0] == 2


def test_engine_journals_who_called_what_without_contents(engine):
    port = engine["api_port"]
    agent = {"User-Agent": "opencode/2.0"}
    rule = {"action": "respond", "host": SECRETS[1], "path": SECRETS[2], "body": SECRETS[3], "device": SERIAL}
    api_post(port, "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                            "params": {"name": "add_rule", "arguments": rule}}, agent)
    api_post(port, "/api/rules", dict(rule, request_headers={"set": {"X": SECRETS[4]}}), {"User-Agent": "curl/8"})
    api_get(port, "/", {"User-Agent": "Mozilla/5.0"})
    api_get(port, "/mcp", agent)
    path = os.path.join(engine["data_dir"], calls.FILE_NAME)
    text = wait_until(lambda: "monitor" in open(path, encoding="utf-8").read() and open(path, encoding="utf-8").read(), 10)
    assert "opencode mcp add_rule ok" in text and "curl http add_rule" in text and "browser http monitor ok" in text
    assert "proxy_status" not in text
    with open(os.path.join(engine["data_dir"], "engine.log"), encoding="utf-8") as stream:
        engine_text = stream.read()
    for secret in SECRETS:
        assert secret not in text
    for secret in (SERIAL, SECRETS[2], SECRETS[3], SECRETS[4]):
        assert secret not in engine_text
    assert "405 GET /mcp" not in engine_text
