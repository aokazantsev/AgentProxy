import io
import os
import time
from dataclasses import dataclass

from .. import VERSION, changelog, paths
from .. import settings as settings_module
from .. import skill
from ..claude import jsonfile

SERVER_NAME = "agentproxy"
ENTRY_ID = "agentproxy-mcp"
CLIENT_MODULE = "@deepseek-ai/dsh-mcp-client"
STATE_FILE = "dsh-integration.json"
PATCH_FILE = "cordis.patch.yml"
BEGIN_MARK = "# >>> AgentProxy"
END_MARK = "# <<< AgentProxy"
STARTUP_TIMEOUT_MS = 10000
WHATS_NEW_DAYS = 3
NOTE_MAX_CHARS = 8000
CLAUDE_CLIENT = "claude-code"


class PatchFileError(jsonfile.JsonFileError):
    pass


@dataclass(frozen=True)
class Environment:
    dsh_home: str
    data_dir: str
    install_dir: str
    proxy_port: int
    api_port: int

    @property
    def skill_dir(self):
        return os.path.join(self.dsh_home, "skills", skill.SKILL_NAME)

    @property
    def patch_file(self):
        return os.path.join(self.dsh_home, PATCH_FILE)

    @property
    def state_file(self):
        return os.path.join(self.data_dir, STATE_FILE)

    @property
    def mcp_url(self):
        return "http://127.0.0.1:{0}/mcp".format(self.api_port)


def dsh_home():
    return os.environ.get("DSH_HOME") or os.path.join(os.path.expanduser("~"), ".dsh")


def detect():
    data_dir = paths.data_dir()
    current, _ = settings_module.load(data_dir)
    return Environment(dsh_home=dsh_home(), data_dir=data_dir, install_dir=paths.install_dir(),
                       proxy_port=current.proxy_port, api_port=current.api_port)


def _same_home(first, second):
    return os.path.normcase(os.path.realpath(first)) == os.path.normcase(os.path.realpath(second))


def _at(env, home):
    return Environment(dsh_home=home, data_dir=env.data_dir, install_dir=env.install_dir,
                       proxy_port=env.proxy_port, api_port=env.api_port)


def _recorded_homes(state):
    if not state:
        return []
    left = state.get("left_behind")
    candidates = [state.get("dsh_home")] + (left if isinstance(left, list) else [left])
    homes = []
    for home in candidates:
        if isinstance(home, str) and home and not any(_same_home(home, known) for known in homes):
            homes.append(home)
    return homes


def _old_homes(env):
    return [home for home in _recorded_homes(read_state(env)) if not _same_home(home, env.dsh_home)]


def recorded(env):
    old = _old_homes(env)
    return _at(env, old[0]) if old else None


def _remove_all(env, homes):
    failed = []
    for home in homes:
        try:
            _remove(_at(env, home))
        except (OSError, jsonfile.JsonFileError) as error:
            failed.append((home, error))
    return failed


def _describe(failed):
    return "; ".join("{0} ({1})".format(home, error) for home, error in failed)


def present(env):
    return os.path.isdir(env.dsh_home)


def block(env):
    return "\n".join([
        BEGIN_MARK + ": MCP server agentproxy, written by AgentProxy (tray menu); edits here are overwritten",
        "- insert:",
        "    - id: " + ENTRY_ID,
        "      name: \"" + CLIENT_MODULE + "\"",
        "      config:",
        "        serverName: " + SERVER_NAME,
        "        transport: streamable-http",
        "        url: " + env.mcp_url,
        "        startupTimeoutMs: " + str(STARTUP_TIMEOUT_MS),
        END_MARK,
    ]) + "\n"


def _read_patch(env):
    target = jsonfile.real_path(env.patch_file)
    if not os.path.exists(target):
        return None
    try:
        with open(target, encoding="utf-8-sig") as stream:
            return stream.read()
    except (OSError, ValueError) as error:
        raise PatchFileError("{0}: {1}; left untouched".format(env.patch_file, error))


def _split(env, text):
    lines = text.replace("\r\n", "\n").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    starts = [index for index, line in enumerate(lines) if line.startswith(BEGIN_MARK)]
    ends = [index for index, line in enumerate(lines) if line.startswith(END_MARK)]
    if not starts and not ends:
        return lines, None
    if len(starts) != 1 or len(ends) != 1 or ends[0] < starts[0]:
        raise PatchFileError("{0}: AgentProxy marks are broken; fix or remove the block between {1} and {2} by hand"
                             .format(env.patch_file, BEGIN_MARK, END_MARK))
    ours = "\n".join(lines[starts[0]:ends[0] + 1]) + "\n"
    return lines[:starts[0]] + lines[ends[0] + 1:], ours


def _is_content(line):
    stripped = line.strip()
    return bool(stripped) and not stripped.startswith("#") and stripped != "---"


def _parse(env, text):
    from ruamel.yaml import YAML
    from ruamel.yaml.error import YAMLError
    try:
        data = YAML(typ="rt").load(io.StringIO(text))
    except YAMLError as error:
        raise PatchFileError("{0} is not valid YAML ({1}); left untouched".format(env.patch_file, error))
    if data is not None and not isinstance(data, list):
        raise PatchFileError("{0} is not a YAML list; left untouched".format(env.patch_file))
    return data


def _without_empty_list(env, lines):
    content = [index for index, line in enumerate(lines) if _is_content(line)]
    if len(content) == 1 and _parse(env, lines[content[0]]) == []:
        return lines[:content[0]] + lines[content[0] + 1:]
    if content and not lines[content[0]].startswith("-"):
        raise PatchFileError("{0}: the top-level list is not written as a block list (\"- ...\"); "
                             "left untouched".format(env.patch_file))
    return lines


def _has_entry(data):
    for entry in data or []:
        if not hasattr(entry, "get"):
            continue
        if entry.get("id") == ENTRY_ID:
            return True
        rows = entry.get("insert")
        if isinstance(rows, list) and any(hasattr(row, "get") and row.get("id") == ENTRY_ID for row in rows):
            return True
    return False


def install_mcp(env):
    text = _read_patch(env)
    if text is not None:
        _parse(env, text)
    rest, _ = _split(env, text or "")
    if _has_entry(_parse(env, "\n".join(rest) + "\n")):
        raise PatchFileError("{0}: an entry with id {1} is already there outside the AgentProxy block; remove it by hand"
                             .format(env.patch_file, ENTRY_ID))
    rest = _without_empty_list(env, rest)
    while rest and not rest[-1].strip():
        rest.pop()
    head = "\n".join(rest) + "\n" if rest else ""
    updated = head + block(env)
    if not isinstance(_parse(env, updated), list):
        raise PatchFileError("{0}: the result is not a YAML list; left untouched".format(env.patch_file))
    jsonfile.save_text(env.patch_file, updated)


def remove_mcp(env):
    text = _read_patch(env)
    if text is None:
        return False
    rest, ours = _split(env, text)
    if ours is None:
        return False
    while rest and not rest[-1].strip():
        rest.pop()
    if not any(line.strip() for line in rest) and not os.path.islink(env.patch_file):
        os.remove(env.patch_file)
        return True
    if not any(_is_content(line) for line in rest):
        rest.append("[]")
    jsonfile.save_text(env.patch_file, "\n".join(rest) + "\n")
    return True


def mcp_installed(env):
    try:
        text = _read_patch(env)
        if text is None:
            return False
        _, ours = _split(env, text)
    except PatchFileError:
        return False
    return ours == block(env)


def render_skill(env, name):
    values = skill.placeholders(env.proxy_port, env.api_port, env.data_dir, env.install_dir, env.skill_dir)
    return skill.render(skill.TEMPLATE_DIR, name, values)


def install_skill(env):
    texts = {name: render_skill(env, name) for name in skill.SKILL_FILES}
    if skill.is_link(os.path.dirname(env.skill_dir)):
        if not os.path.isfile(os.path.join(env.skill_dir, skill.SKILL_FILES[0])):
            raise PatchFileError("{0} is a link to {1} without the agentproxy skill; connect Claude Code first "
                                 "or replace the link with a folder".format(os.path.dirname(env.skill_dir),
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
        raise PatchFileError("DeepSeek Harness not found: no {0}. Start DeepSeek Harness once, then connect again"
                             .format(env.dsh_home))
    first = not os.path.exists(env.state_file)
    previous = read_state(env)
    old = _old_homes(env)
    install_mcp(env)
    try:
        install_skill(env)
    except BaseException:
        if first:
            try:
                remove_mcp(env)
            except Exception:
                pass
        raise
    old_version = previous.get("version") if previous else None
    state = {
        "version": VERSION,
        "dsh_home": env.dsh_home,
        "previous_version": old_version if old_version and old_version != VERSION else (previous or {}).get("previous_version"),
        "updated_at": now if now is not None else time.time(),
    }
    if previous and old_version == VERSION:
        state["updated_at"] = previous.get("updated_at", state["updated_at"])
    jsonfile.save(env.state_file, state)
    failed = _remove_all(env, old)
    if failed:
        jsonfile.save(env.state_file, dict(state, left_behind=[home for home, _ in failed]))
        raise PatchFileError("connected in {0}, but the old connection is not removed from {1}; fix it and connect "
                             "again".format(env.dsh_home, _describe(failed)))
    return state


def _remove(env):
    return {"mcp": remove_mcp(env), "skill": False if skill.shared(env.skill_dir) else skill.remove_dir(env.skill_dir)}


def uninstall(env):
    homes = _recorded_homes(read_state(env)) or [env.dsh_home]
    result = _remove(_at(env, homes[0]))
    failed = _remove_all(env, homes[1:])
    if os.path.exists(env.state_file):
        os.remove(env.state_file)
    if failed:
        raise PatchFileError("disconnected from {0}, but not removed from {1}; remove the AgentProxy block and skill "
                             "there by hand".format(homes[0], _describe(failed)))
    return result


def status(env):
    state = read_state(env)
    return {
        "installed": state is not None,
        "present": present(env),
        "version": state.get("version") if state else None,
        "mcp": mcp_installed(env),
        "skill": skill_current(env),
        "dsh_home": env.dsh_home,
    }


def refresh(env, now=None):
    state = read_state(env)
    if state is None:
        return "not installed"
    if not present(env):
        return "DeepSeek Harness not found"
    current = status(env)
    if state.get("version") == VERSION and current["mcp"] and current["skill"] and recorded(env) is None:
        return "up to date"
    install(env, now)
    return "refreshed"


def recent_update(env, now=None):
    state = read_state(env)
    if not state or not state.get("previous_version"):
        return None
    now = now if now is not None else time.time()
    if now - state.get("updated_at", 0) > WHATS_NEW_DAYS * 24 * 3600:
        return None
    return state["previous_version"]


def update_note(env, client_name, now=None):
    if client_name == CLAUDE_CLIENT:
        return ""
    since = recent_update(env, now)
    if not since or since == VERSION:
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
