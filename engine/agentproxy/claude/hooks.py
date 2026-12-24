import json
import os
import urllib.error
import urllib.request

from .. import VERSION
from . import integration
from .sessions import SeenVersions

STATUS_TIMEOUT_SECONDS = 1.5
STATUS_CLIENT = "agentproxy-cli/" + VERSION


def fetch_status(env, on_error=None):
    url = "http://127.0.0.1:{0}/api/status".format(env.api_port)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        request = urllib.request.Request(url, headers={"User-Agent": STATUS_CLIENT})
        with opener.open(request, timeout=STATUS_TIMEOUT_SECONDS) as response:
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError) as error:
        if on_error is not None:
            on_error(error)
        return None


def describe(env, status):
    if status is None:
        exe = os.path.join(env.install_dir, "AgentProxy.exe")
        return ("AgentProxy {0} установлен, но движок не отвечает на 127.0.0.1:{1}: MCP-инструменты agentproxy "
                "недоступны. Запуск без ожидания: explorer.exe \"{2}\" (не вызывать exe напрямую из Bash — команда повиснет), или значок в трее. Журналы: {3}\\log.txt, {3}\\engine.log."
                .format(VERSION, env.api_port, exe, env.data_dir))
    proxy = status.get("proxy") if isinstance(status.get("proxy"), dict) else {}
    if proxy.get("paused") == "charles":
        state = ("выключен, пока запущен Charles (настройка трея), и включится сам, когда Charles закроют; MCP и история "
                 "доступны")
    elif proxy.get("running") is True:
        state = "работает"
    else:
        state = "запущен, но прокси не слушает порт (см. engine.log)"
    flows = status.get("flows")
    rules = status.get("rules") if isinstance(status.get("rules"), dict) else {}
    enabled = rules.get("enabled")
    active = rules.get("active")
    rules_note = ""
    if isinstance(enabled, int) and not isinstance(enabled, bool) and enabled > 0:
        rules_note = " Включённых правил подмены: {0}".format(enabled)
        if isinstance(active, int) and not isinstance(active, bool) and active < enabled:
            rules_note += " (действуют {0}, исчерпавшие times оживут после перезапуска движка)".format(active)
        rules_note += " — они меняют ответы приложению; list_rules покажет их, ненужные выключить или удалить."
    if rules.get("problem"):
        rules_note += " С файлом правил подмены проблема — причина в list_rules (counts.problem)."
    return ("AgentProxy {0} {1}: прокси 127.0.0.1:{2}, MCP-сервер agentproxy, монитор http://127.0.0.1:{3}/, "
            "записано запросов: {4}. Как работать — скилл agentproxy."
            .format(VERSION, state, env.proxy_port, env.api_port,
                    flows if isinstance(flows, int) and not isinstance(flows, bool) else "?")) + rules_note


def session_start_context(env, hook_input, status=None, now=None):
    parts = [describe(env, status)]
    session_id = hook_input.get("session_id") if isinstance(hook_input, dict) else None
    seen = SeenVersions(env.data_dir)
    previous = seen.get(session_id) if session_id else None
    if previous is None or previous == VERSION:
        previous = integration.recent_update(env, now)
    if previous:
        parts.append(integration.update_notice(env, previous))
    if session_id:
        seen.remember(session_id, VERSION, now)
    return "\n\n".join(part for part in parts if part)


def prompt_context(env, hook_input, now=None):
    session_id = hook_input.get("session_id") if isinstance(hook_input, dict) else None
    if not session_id:
        return ""
    seen = SeenVersions(env.data_dir)
    previous = seen.get(session_id)
    if previous == VERSION:
        return ""
    seen.remember(session_id, VERSION, now)
    if previous is None:
        return ""
    return integration.update_notice(env, previous)


def hook_output(event, context):
    if not context:
        return {}
    return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": context}}
