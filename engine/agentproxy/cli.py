import argparse
import json
import logging
import sys
import time

from . import VERSION, calls, logs, paths
from .claude import hooks, integration
from .claude.jsonfile import JsonFileError
from .dsh import integration as dsh_integration
from .firewall import ALLOWED, Firewall, FirewallError
from .opencode import integration as opencode_integration

EXIT_OK = 0
EXIT_FAILED = 1
WAIT_POLL_SECONDS = 0.5


def emit(data):
    sys.stdout.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def read_hook_input():
    try:
        text = sys.stdin.read()
    except (OSError, ValueError):
        return {}
    try:
        data = json.loads(text) if text.strip() else {}
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def proxy_field(status, name):
    return (status.get("proxy") or {}).get(name) if isinstance(status, dict) else None


def is_running(status):
    return bool(proxy_field(status, "running"))


def is_up(status):
    return is_running(status) or bool(proxy_field(status, "paused"))


def command_status(args):
    env = integration.detect(use_cli=False)
    deadline = time.monotonic() + args.wait
    status = hooks.fetch_status(env)
    while not is_up(status) and time.monotonic() < deadline:
        time.sleep(WAIT_POLL_SECONDS)
        status = hooks.fetch_status(env)
    emit({"version": VERSION, "engine": status, "running": is_running(status), "paused": proxy_field(status, "paused"),
          "claude": integration.status(env), "dsh": dsh_integration.status(dsh_integration.detect()),
          "opencode": opencode_integration.status(opencode_integration.detect())})
    return EXIT_OK if is_up(status) else EXIT_FAILED


def command_claude(args):
    env = integration.detect(use_cli=not args.no_cli)
    log = logging.getLogger("agentproxy.cli")
    try:
        if args.action == "install":
            result = integration.install(env)
        elif args.action == "uninstall":
            result = integration.uninstall(env)
        elif args.action == "refresh":
            result = {"result": integration.refresh(env)}
        else:
            result = integration.status(env)
    except (JsonFileError, OSError, ValueError) as error:
        log.error("claude %s failed: %s", args.action, error)
        emit({"error": str(error)})
        return EXIT_FAILED
    log.info("claude %s: %s", args.action, result)
    emit(result)
    return EXIT_OK


def command_dsh(args):
    env = dsh_integration.detect()
    log = logging.getLogger("agentproxy.cli")
    try:
        if args.action == "install":
            result = dsh_integration.install(env)
        elif args.action == "uninstall":
            result = dsh_integration.uninstall(env)
        elif args.action == "refresh":
            result = {"result": dsh_integration.refresh(env)}
        else:
            result = dsh_integration.status(env)
    except (JsonFileError, OSError, ValueError) as error:
        log.error("dsh %s failed: %s", args.action, error)
        emit({"error": str(error)})
        return EXIT_FAILED
    log.info("dsh %s: %s", args.action, result)
    emit(result)
    return EXIT_OK


def command_opencode(args):
    env = opencode_integration.detect()
    log = logging.getLogger("agentproxy.cli")
    try:
        if args.action == "install":
            result = opencode_integration.install(env)
        elif args.action == "uninstall":
            result = opencode_integration.uninstall(env)
        elif args.action == "refresh":
            result = {"result": opencode_integration.refresh(env)}
        else:
            result = opencode_integration.status(env)
    except (JsonFileError, OSError, ValueError) as error:
        log.error("opencode %s failed: %s", args.action, error)
        emit({"error": str(error)})
        return EXIT_FAILED
    log.info("opencode %s: %s", args.action, result)
    emit(result)
    return EXIT_OK


def command_firewall(args):
    firewall = Firewall(paths.data_dir())
    try:
        if args.action == "remove":
            removed = firewall.remove()
            emit({"removed": removed})
            return EXIT_OK if removed else EXIT_FAILED
        state = firewall.request(again=True) if args.action == "allow" else firewall.view()
    except FirewallError as error:
        emit({"error": str(error)})
        return EXIT_FAILED
    emit({"firewall": state})
    return EXIT_OK if state == ALLOWED else EXIT_FAILED


def log_silent_engine(error):
    logging.getLogger("agentproxy.cli").warning(
        "session-start hook: engine did not answer on the API port, the session was told so: %s", error)


def command_calls(args):
    emit(calls.summary(paths.data_dir(), args.days))
    return EXIT_OK


def positive(text):
    value = int(text)
    if not 1 <= value <= 3660:
        raise argparse.ArgumentTypeError("must be 1..3660")
    return value


def command_hook(args):
    env = integration.detect(use_cli=False)
    hook_input = read_hook_input()
    try:
        context = hooks.session_start_context(env, hook_input, hooks.fetch_status(env, log_silent_engine))
    except Exception as error:
        logging.getLogger("agentproxy.cli").exception("session-start hook failed")
        context = "AgentProxy {0}: хук старта сессии упал ({1}), подробности в {2}\\cli.log.".format(
            VERSION, error, env.data_dir)
    emit(hooks.hook_output("SessionStart", context))
    return EXIT_OK


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="agentproxy", description="AgentProxy {0}".format(VERSION))
    sub = parser.add_subparsers(dest="command", required=True)
    status = sub.add_parser("status", help="engine and agent integrations state as JSON")
    status.add_argument("--wait", type=int, default=0, metavar="SECONDS",
                        help="wait up to SECONDS for the proxy to start listening")
    claude = sub.add_parser("claude", help="Claude Code integration: MCP server, skill, hooks")
    claude.add_argument("action", choices=["install", "uninstall", "refresh", "status"])
    claude.add_argument("--no-cli", action="store_true", help="edit ~/.claude.json directly instead of `claude mcp`")
    dsh = sub.add_parser("dsh", help="DeepSeek Harness integration: MCP server, skill")
    dsh.add_argument("action", choices=["install", "uninstall", "refresh", "status"])
    opencode = sub.add_parser("opencode", help="OpenCode integration: MCP server, skill")
    opencode.add_argument("action", choices=["install", "uninstall", "refresh", "status"])
    firewall = sub.add_parser("firewall", help="Windows Firewall rule that lets devices in over Wi-Fi")
    firewall.add_argument("action", choices=["allow", "status", "remove"])
    calls_parser = sub.add_parser("calls", help="which tools, fields and agents were used, from calls.log, as JSON")
    calls_parser.add_argument("--days", type=positive, default=30)
    hook = sub.add_parser("hook", help="entry point for Claude Code hooks")
    hook.add_argument("event", choices=["session-start"])
    args = parser.parse_args(argv)
    logs.setup(paths.ensure(paths.data_dir()), file_name="cli.log")
    handlers = {"status": command_status, "claude": command_claude, "dsh": command_dsh,
                "opencode": command_opencode, "firewall": command_firewall, "hook": command_hook,
                "calls": command_calls}
    return handlers[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
