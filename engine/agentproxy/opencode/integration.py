import os
import time
from dataclasses import dataclass

from .. import VERSION, changelog, paths
from .. import settings as settings_module
from .. import skill
from ..claude import jsonfile

SERVER_NAME = "agentproxy"
CONFIG_NAME = "opencode.json"
SKILL_NAME = skill.SKILL_NAME
STATE_FILE = "opencode-integration.json"
SETTINGS_DIR = ".config"
OPENCODE_DIR = "opencode"
WHATS_NEW_DAYS = 3
NOTE_MAX_CHARS = 8000
CLAUDE_CLIENT = "claude-code"


class ConfigFileError(jsonfile.JsonFileError):
    pass


@dataclass(frozen=True)
class Environment:
    config_dir: str
    data_dir: str
    install_dir: str
    proxy_port: int
    api_port: int

    @property
    def config_file(self):
        return os.path.join(self.config_dir, CONFIG_NAME)

    @property
    def skill_dir(self):
        return os.path.join(self.config_dir, "skills", SKILL_NAME)

    @property
    def state_file(self):
        return os.path.join(self.data_dir, STATE_FILE)

    @property
    def mcp_url(self):
        return "http://127.0.0.1:{0}/mcp".format(self.api_port)


def config_dir():
    configured = os.environ.get("OPENCODE_CONFIG_DIR")
    if configured:
        return configured
    return os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), SETTINGS_DIR), OPENCODE_DIR)


def detect():
    data_dir = paths.data_dir()
    current, _ = settings_module.load(data_dir)
    return Environment(config_dir=config_dir(), data_dir=data_dir, install_dir=paths.install_dir(),
                       proxy_port=current.proxy_port, api_port=current.api_port)


def _same_dir(first, second):
    if not isinstance(first, str) or not isinstance(second, str):
        return False
    return os.path.normcase(os.path.realpath(first)) == os.path.normcase(os.path.realpath(second))


def _at(env, directory):
    return Environment(config_dir=directory, data_dir=env.data_dir, install_dir=env.install_dir,
                       proxy_port=env.proxy_port, api_port=env.api_port)


def _left_entries(state):
    left = state.get("left_behind") if state else None
    if not isinstance(left, list):
        left = [left] if left else []
    entries = []
    for item in left:
        if isinstance(item, dict) and isinstance(item.get("dir"), str):
            entries.append((item["dir"], bool(item.get("created"))))
        elif isinstance(item, str) and item:
            entries.append((item, False))
    return entries


def _recorded_dirs(state):
    if not state:
        return []
    candidates = [state.get("config_dir")] + [directory for directory, _ in _left_entries(state)]
    dirs = []
    for directory in candidates:
        if isinstance(directory, str) and directory and not any(_same_dir(directory, known) for known in dirs):
            dirs.append(directory)
    return dirs


def _created_for(state, directory):
    if not state:
        return False
    if isinstance(state.get("config_dir"), str) and _same_dir(state["config_dir"], directory):
        return bool(state.get("created_file"))
    for recorded, created in _left_entries(state):
        if _same_dir(recorded, directory):
            return created
    return False


def _old_dirs(env):
    state = read_state(env)
    return [(directory, _created_for(state, directory)) for directory in _recorded_dirs(state)
            if not _same_dir(directory, env.config_dir)]


def recorded(env):
    old = _old_dirs(env)
    return _at(env, old[0][0]) if old else None


def _describe(failed):
    return "; ".join("{0} ({1})".format(directory, error) for directory, _, error in failed)


def present(env):
    return os.path.isdir(env.config_dir)


def entry(env):
    return {"type": "remote", "url": env.mcp_url, "oauth": False}


def _load(env):
    return jsonfile.load(env.config_file, {})


def _save(env, data):
    jsonfile.save(env.config_file, data)


def _servers(data):
    mcp = data.get("mcp")
    if not isinstance(mcp, dict):
        return None
    servers = mcp.get("servers")
    return servers if isinstance(servers, dict) else None


def install_mcp(env):
    data = _load(env)
    if not isinstance(data, dict):
        raise ConfigFileError(env.config_file + " is not a JSON object; left untouched")
    mcp = data.get("mcp")
    if mcp is not None and not isinstance(mcp, dict):
        raise ConfigFileError(env.config_file + ": \"mcp\" is not an object; left untouched")
    if not isinstance(mcp, dict):
        mcp = {}
        data["mcp"] = mcp
    servers = mcp.get("servers")
    if servers is not None and not isinstance(servers, dict):
        raise ConfigFileError(env.config_file + ": \"mcp.servers\" is not an object; left untouched")
    if not isinstance(servers, dict):
        servers = {}
        mcp["servers"] = servers
    servers[SERVER_NAME] = entry(env)
    _save(env, data)


def remove_mcp(env, remove_file=False):
    if not os.path.exists(jsonfile.real_path(env.config_file)):
        return False
    data = _load(env)
    if not isinstance(data, dict):
        return False
    servers = _servers(data)
    if servers is None or SERVER_NAME not in servers:
        return False
    del servers[SERVER_NAME]
    if not servers:
        data["mcp"].pop("servers", None)
    if isinstance(data.get("mcp"), dict) and not data["mcp"]:
        data.pop("mcp", None)
    if not data and remove_file:
        os.remove(jsonfile.real_path(env.config_file))
        return True
    _save(env, data)
    return True


def mcp_installed(env):
    try:
        data = _load(env)
    except jsonfile.JsonFileError:
        return False
    servers = _servers(data) if isinstance(data, dict) else None
    current = servers.get(SERVER_NAME) if isinstance(servers, dict) else None
    return isinstance(current, dict) and current == entry(env)


def render_skill(env, name):
    values = skill.placeholders(env.proxy_port, env.api_port, env.data_dir, env.install_dir, env.skill_dir)
    return skill.render(skill.TEMPLATE_DIR, name, values)


def install_skill(env):
    texts = {name: render_skill(env, name) for name in skill.SKILL_FILES}
    if skill.is_link(os.path.dirname(env.skill_dir)):
        if not os.path.isfile(os.path.join(env.skill_dir, skill.SKILL_FILES[0])):
            raise ConfigFileError("{0} is a link to {1} without the agentproxy skill; connect the agent that owns it "
                                 "first or replace the link with a folder".format(os.path.dirname(env.skill_dir),
                                                                                 os.path.realpath(os.path.dirname(env.skill_dir))))
        return
    if skill.is_link(env.skill_dir):
        skill.unlink(env.skill_dir)
    skill.write(env.skill_dir, texts)


def skill_current(env):
    if skill.is_link(os.path.dirname(env.skill_dir)):
        return os.path.isfile(os.path.join(env.skill_dir, skill.SKILL_FILES[0]))
    if skill.is_link(env.skill_dir):
        return False
    try:
        texts = {name: render_skill(env, name) for name in skill.SKILL_FILES}
    except (OSError, ValueError):
        return False
    return skill.matches(env.skill_dir, texts)


def read_state(env):
    try:
        state = jsonfile.load(env.state_file, None)
    except jsonfile.JsonFileError:
        return None
    return state if isinstance(state, dict) else None


def install(env, now=None):
    if not present(env):
        raise ConfigFileError("OpenCode not found: no {0}. Start OpenCode once, then connect again"
                             .format(env.config_dir))
    first = not os.path.exists(env.state_file)
    previous = read_state(env)
    old = _old_dirs(env)
    same_dir = bool(previous) and _same_dir(previous.get("config_dir"), env.config_dir)
    existed = os.path.exists(jsonfile.real_path(env.config_file))
    install_mcp(env)
    try:
        install_skill(env)
    except BaseException:
        if first:
            try:
                remove_mcp(env, remove_file=not existed)
            except Exception:
                pass
        raise
    created = bool(previous.get("created_file")) if same_dir and existed else not existed
    old_version = previous.get("version") if previous else None
    state = {
        "version": VERSION,
        "config_dir": env.config_dir,
        "created_file": created,
        "previous_version": old_version if old_version and old_version != VERSION else (previous or {}).get("previous_version"),
        "updated_at": now if now is not None else time.time(),
    }
    if previous and old_version == VERSION:
        state["updated_at"] = previous.get("updated_at", state["updated_at"])
    jsonfile.save(env.state_file, state)
    failed = _remove_all(env, old)
    if failed:
        jsonfile.save(env.state_file, dict(state, left_behind=[{"dir": directory, "created": flag}
                                                              for directory, flag, _ in failed]))
        raise ConfigFileError("connected in {0}, but the old connection is not removed from {1}; fix it and connect "
                             "again".format(env.config_dir, _describe(failed)))
    return state


def _remove(env, remove_file):
    return {"mcp": remove_mcp(env, remove_file=remove_file),
            "skill": False if skill.shared(env.skill_dir) else skill.remove_dir(env.skill_dir)}


def _remove_all(env, entries):
    failed = []
    for directory, remove_file in entries:
        try:
            _remove(_at(env, directory), remove_file)
        except (OSError, jsonfile.JsonFileError) as error:
            failed.append((directory, remove_file, error))
    return failed


def uninstall(env):
    state = read_state(env)
    entries = [(directory, _created_for(state, directory)) for directory in _recorded_dirs(state)] or [(env.config_dir, False)]
    result = _remove(_at(env, entries[0][0]), entries[0][1])
    failed = _remove_all(env, entries[1:])
    if os.path.exists(env.state_file):
        os.remove(env.state_file)
    if failed:
        raise ConfigFileError("disconnected from {0}, but not removed from {1}; remove the AgentProxy entry and skill "
                             "there by hand".format(entries[0][0], _describe(failed)))
    return result


def status(env):
    state = read_state(env)
    return {
        "installed": state is not None,
        "present": present(env),
        "version": state.get("version") if state else None,
        "mcp": mcp_installed(env),
        "skill": skill_current(env),
        "config_dir": env.config_dir,
    }


def refresh(env, now=None):
    state = read_state(env)
    if state is None:
        return "not installed"
    if not present(env):
        return "OpenCode not found"
    current = status(env)
    if state.get("version") == VERSION and current["mcp"] and current["skill"] and recorded(env) is None:
        return "up to date"
    install(env, now)
    return "refreshed"


def update_note(env, client_name, now=None):
    if client_name == CLAUDE_CLIENT:
        return ""
    state = read_state(env)
    if not state or not state.get("previous_version"):
        return ""
    now = now if now is not None else time.time()
    if now - state.get("updated_at", 0) > WHATS_NEW_DAYS * 24 * 3600:
        return ""
    since = state["previous_version"]
    if since == VERSION:
        return ""
    entries = changelog.newer_than(changelog.read(os.path.join(env.install_dir, "CHANGELOG.md")), since, VERSION)
    lines = ["AgentProxy was updated {0} -> {1}. Re-read the agentproxy skill: tools and rules may have changed. "
             "Tools added in this version appear only in a new session; until then the HTTP API "
             "http://127.0.0.1:{2}/api/... gives the same data.".format(since, VERSION, env.api_port)]
    changes = changelog.render(entries)
    if changes:
        lines.append("What's new (CHANGELOG):")
        lines.append(changes)
    note = "\n".join(lines)
    return note if len(note) <= NOTE_MAX_CHARS else note[:NOTE_MAX_CHARS - 1] + "…"
