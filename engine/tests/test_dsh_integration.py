import io
import json
import os
import subprocess
import sys

import pytest
from ruamel.yaml import YAML

from agentproxy import VERSION, cli, mcp, skill
from agentproxy.dsh import integration


@pytest.fixture
def env(tmp_path):
    home = tmp_path / "dsh"
    home.mkdir()
    install_dir = tmp_path / "install"
    install_dir.mkdir()
    (install_dir / "CHANGELOG.md").write_text(
        "# Changelog\n\n## {0} — 2026-12-03\n- dsh support\n\n## 0.0.9 — 2026-10-01\n- old\n".format(VERSION),
        encoding="utf-8")
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    return integration.Environment(dsh_home=str(home), data_dir=str(data_dir), install_dir=str(install_dir),
                                   proxy_port=8890, api_port=8891)


USER_PATCH = (
    "# my settings\n"
    "- id: agent-default-model\n"
    "  config:\n"
    "    model: !!js process.env.MODEL ?? 'x'\n"
    "- id: mcp-manager\n"
    "  config:\n"
    "    servers:\n"
    "      figma:\n"
    "        transport: stdio\n"
    "        command: npx\n"
)


def read(path):
    with open(path, encoding="utf-8") as stream:
        return stream.read()


def parsed(path):
    return YAML(typ="rt").load(io.StringIO(read(path)))


def our_rows(data):
    return [row for entry in data or [] for row in entry.get("insert", []) if row.get("id") == integration.ENTRY_ID]


def test_install_creates_home_patch_skill_and_state(env):
    state = integration.install(env, now=100)
    rows = our_rows(parsed(env.patch_file))
    assert rows == [{"id": integration.ENTRY_ID, "name": integration.CLIENT_MODULE,
                     "config": {"serverName": "agentproxy", "transport": "streamable-http",
                                "url": "http://127.0.0.1:8891/mcp", "startupTimeoutMs": 10000}}]
    text = read(os.path.join(env.skill_dir, "SKILL.md"))
    assert "{{" not in text and os.path.join(env.skill_dir, "rules.md") in text
    assert state["version"] == VERSION
    assert integration.status(env) == {"installed": True, "present": True, "version": VERSION, "mcp": True,
                                       "skill": True, "dsh_home": env.dsh_home}


def test_install_keeps_user_entries_and_uninstall_restores_them(env):
    with open(env.patch_file, "w", encoding="utf-8") as stream:
        stream.write(USER_PATCH)
    integration.install(env)
    text = read(env.patch_file)
    assert text.startswith(USER_PATCH)
    assert len(parsed(env.patch_file)) == 3
    integration.install(env)
    assert read(env.patch_file) == text
    assert integration.uninstall(env) == {"mcp": True, "skill": True}
    assert read(env.patch_file) == USER_PATCH
    assert not os.path.exists(env.skill_dir)


def test_empty_flow_list_is_replaced_and_comes_back(env):
    with open(env.patch_file, "w", encoding="utf-8") as stream:
        stream.write("# header\n[]\n")
    integration.install(env)
    assert "[]" not in read(env.patch_file)
    assert len(parsed(env.patch_file)) == 1
    integration.uninstall(env)
    assert read(env.patch_file) == "# header\n[]\n"
    assert parsed(env.patch_file) == []


def test_uninstall_removes_file_it_created(env):
    integration.install(env)
    integration.uninstall(env)
    assert not os.path.exists(env.patch_file)


@pytest.mark.parametrize("content", ["[{id: x}]\n", "- id: [\n", "id: x\n"])
def test_unusual_patch_is_left_untouched(env, content):
    with open(env.patch_file, "w", encoding="utf-8") as stream:
        stream.write(content)
    with pytest.raises(integration.PatchFileError):
        integration.install(env)
    assert read(env.patch_file) == content
    assert not os.path.exists(env.state_file)


def test_broken_marks_are_refused(env):
    with open(env.patch_file, "w", encoding="utf-8") as stream:
        stream.write(USER_PATCH + integration.BEGIN_MARK + "\n- insert: []\n")
    with pytest.raises(integration.PatchFileError):
        integration.install(env)
    with pytest.raises(integration.PatchFileError):
        integration.uninstall(env)
    assert integration.status(env)["mcp"] is False


def test_port_change_is_seen_and_refreshed(env):
    integration.install(env)
    moved = integration.Environment(dsh_home=env.dsh_home, data_dir=env.data_dir, install_dir=env.install_dir,
                                    proxy_port=9990, api_port=9991)
    assert integration.status(moved)["mcp"] is False
    assert integration.status(moved)["skill"] is False
    assert integration.refresh(moved) == "refreshed"
    assert our_rows(parsed(env.patch_file))[0]["config"]["url"] == "http://127.0.0.1:9991/mcp"
    assert integration.refresh(moved) == "up to date"


def test_refresh_does_nothing_when_not_connected(env):
    assert integration.refresh(env) == "not installed"
    assert not os.path.exists(env.patch_file)


def test_install_refuses_without_dsh(tmp_path, env):
    missing = integration.Environment(dsh_home=str(tmp_path / "none"), data_dir=env.data_dir,
                                      install_dir=env.install_dir, proxy_port=1, api_port=2)
    with pytest.raises(integration.PatchFileError):
        integration.install(missing)
    assert not os.path.exists(missing.dsh_home)
    assert integration.status(missing)["present"] is False


def test_skill_link_is_replaced_without_touching_its_target(env, tmp_path):
    target = tmp_path / "claude-skill"
    target.mkdir()
    (target / "SKILL.md").write_text("claude copy", encoding="utf-8")
    os.makedirs(os.path.dirname(env.skill_dir))
    subprocess.run(["cmd", "/c", "mklink", "/J", env.skill_dir, str(target)], check=True, capture_output=True)
    assert skill.is_link(env.skill_dir)
    assert integration.status(env)["skill"] is False
    integration.install(env)
    assert not skill.is_link(env.skill_dir)
    assert (target / "SKILL.md").read_text(encoding="utf-8") == "claude copy"
    assert not (target / "rules.md").exists()
    integration.uninstall(env)
    assert (target / "SKILL.md").exists()


def test_uninstall_leaves_a_linked_skill_alone(env, tmp_path):
    target = tmp_path / "linked"
    target.mkdir()
    os.makedirs(os.path.dirname(env.skill_dir))
    subprocess.run(["cmd", "/c", "mklink", "/J", env.skill_dir, str(target)], check=True, capture_output=True)
    assert integration.uninstall(env) == {"mcp": False, "skill": False}
    assert skill.is_link(env.skill_dir)


def test_uninstall_of_linked_skill_keeps_target(env, tmp_path):
    target = tmp_path / "elsewhere"
    target.mkdir()
    (target / "SKILL.md").write_text("keep", encoding="utf-8")
    os.makedirs(os.path.dirname(env.skill_dir))
    subprocess.run(["cmd", "/c", "mklink", "/J", env.skill_dir, str(target)], check=True, capture_output=True)
    assert skill.remove_dir(env.skill_dir) is False
    assert skill.is_link(env.skill_dir)
    assert (target / "SKILL.md").read_text(encoding="utf-8") == "keep"


def test_shared_skills_folder_is_neither_written_nor_removed(env, tmp_path):
    shared = tmp_path / "shared-skills"
    (shared / "agentproxy").mkdir(parents=True)
    (shared / "agentproxy" / "SKILL.md").write_text("claude copy", encoding="utf-8")
    subprocess.run(["cmd", "/c", "mklink", "/J", os.path.join(env.dsh_home, "skills"), str(shared)],
                   check=True, capture_output=True)
    assert skill.shared(env.skill_dir)
    integration.install(env)
    assert (shared / "agentproxy" / "SKILL.md").read_text(encoding="utf-8") == "claude copy"
    assert integration.status(env)["skill"] is True
    assert integration.uninstall(env)["skill"] is False
    assert (shared / "agentproxy" / "SKILL.md").exists()


def test_uninstall_keeps_foreign_files_in_skill_folder(env):
    integration.install(env)
    with open(os.path.join(env.skill_dir, "notes.md"), "w", encoding="utf-8") as stream:
        stream.write("mine")
    assert integration.uninstall(env)["skill"] is True
    assert sorted(os.listdir(env.skill_dir)) == ["notes.md"]


def test_failed_skill_rolls_back_the_block(env, monkeypatch):
    with open(env.patch_file, "w", encoding="utf-8") as stream:
        stream.write(USER_PATCH)

    def broken(*args):
        raise OSError("denied")

    monkeypatch.setattr(skill, "write", broken)
    with pytest.raises(OSError):
        integration.install(env)
    assert read(env.patch_file) == USER_PATCH
    assert not os.path.exists(env.state_file)


@pytest.mark.parametrize("content", ["- insert:\n    - id: agentproxy-mcp\n      name: x\n",
                                     "- insert:\n    - id: \"agentproxy-mcp\" # mine\n      name: x\n"])
def test_entry_outside_the_block_is_refused(env, content):
    with open(env.patch_file, "w", encoding="utf-8") as stream:
        stream.write(content)
    with pytest.raises(integration.PatchFileError):
        integration.install(env)
    assert read(env.patch_file) == content


@pytest.mark.parametrize("content", ["[] # nothing\n", "---\n[]\n", "# a\n---\n- id: x\n  config: {}\n"])
def test_other_valid_patches_round_trip(env, content):
    with open(env.patch_file, "w", encoding="utf-8") as stream:
        stream.write(content)
    integration.install(env)
    assert len(our_rows(parsed(env.patch_file))) == 1
    integration.uninstall(env)
    assert not os.path.exists(env.patch_file) or our_rows(parsed(env.patch_file)) == []


def test_unusual_line_breaks_inside_values_survive(env):
    content = "- id: x\n  config:\n    t: \"a\u2028b\"\n"
    with open(env.patch_file, "w", encoding="utf-8") as stream:
        stream.write(content)
    integration.install(env)
    integration.uninstall(env)
    assert read(env.patch_file) == content


def moved_env(env, home):
    os.makedirs(home)
    return integration.Environment(dsh_home=home, data_dir=env.data_dir, install_dir=env.install_dir,
                                   proxy_port=env.proxy_port, api_port=env.api_port)


def test_uninstall_uses_the_remembered_home(env, tmp_path):
    integration.install(env)
    assert json.loads(read(env.state_file))["dsh_home"] == env.dsh_home
    other = moved_env(env, str(tmp_path / "other"))
    integration.uninstall(other)
    assert not os.path.exists(env.patch_file)
    assert not os.path.exists(env.skill_dir)


def test_reconnect_moves_to_the_new_home(env, tmp_path):
    integration.install(env)
    other = moved_env(env, str(tmp_path / "other"))
    assert integration.status(other)["mcp"] is False
    assert integration.refresh(other) == "refreshed"
    assert not os.path.exists(env.patch_file)
    assert len(our_rows(parsed(other.patch_file))) == 1
    assert json.loads(read(env.state_file))["dsh_home"] == other.dsh_home


def test_shared_skills_folder_without_skill_is_refused(env, tmp_path):
    shared = tmp_path / "empty-skills"
    shared.mkdir()
    subprocess.run(["cmd", "/c", "mklink", "/J", os.path.join(env.dsh_home, "skills"), str(shared)],
                   check=True, capture_output=True)
    with pytest.raises(integration.PatchFileError):
        integration.install(env)
    assert not os.path.exists(env.patch_file)
    assert not os.path.exists(env.state_file)


def test_document_marker_alone_gets_an_empty_list(env):
    with open(env.patch_file, "w", encoding="utf-8") as stream:
        stream.write("# c\n---\n[]\n")
    integration.install(env)
    integration.uninstall(env)
    assert read(env.patch_file) == "# c\n---\n[]\n"


def test_update_note_for_other_agents_only(env):
    with open(env.state_file, "w", encoding="utf-8") as stream:
        json.dump({"version": "0.0.9", "updated_at": 1}, stream)
    integration.install(env, now=1000)
    note = integration.update_note(env, "dsh", now=2000)
    assert "0.0.9 -> " + VERSION in note and "dsh support" in note and "- old" not in note
    assert integration.update_note(env, integration.CLAUDE_CLIENT, now=2000) == ""
    assert integration.update_note(env, "dsh", now=1000 + 4 * 24 * 3600) == ""


def test_update_note_reaches_mcp_instructions(env, monkeypatch):
    monkeypatch.setattr(integration, "detect", lambda: env)
    monkeypatch.setattr(integration, "update_note", lambda environment, name, now=None: "NOTE " + str(name))
    message = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"clientInfo": {"name": "dsh"}}}
    import asyncio
    result = asyncio.run(mcp.handle_message(None, message))["result"]
    assert result["instructions"] == mcp.INSTRUCTIONS + "\n\nNOTE dsh"


def test_skill_description_is_strict_yaml():
    text = read(os.path.join(skill.TEMPLATE_DIR, "SKILL.md"))
    front = text.split("---\n")[1]
    data = YAML(typ="safe").load(front)
    assert data["name"] == skill.SKILL_NAME
    assert "Claude" not in data["description"]


def test_cli_dsh_commands(env, monkeypatch, capsys):
    monkeypatch.setattr(integration, "detect", lambda: env)
    monkeypatch.setenv("AGENTPROXY_DATA_DIR", env.data_dir)
    monkeypatch.setattr(cli.logs, "setup", lambda *args, **kwargs: None)
    assert cli.main(["dsh", "install"]) == cli.EXIT_OK
    assert json.loads(capsys.readouterr().out)["version"] == VERSION
    assert cli.main(["dsh", "status"]) == cli.EXIT_OK
    assert json.loads(capsys.readouterr().out)["mcp"] is True
    with open(env.patch_file, "a", encoding="utf-8") as stream:
        stream.write(integration.BEGIN_MARK + "\n")
    assert cli.main(["dsh", "uninstall"]) == cli.EXIT_FAILED
    assert "marks are broken" in json.loads(capsys.readouterr().out)["error"]


def test_move_keeps_new_state_when_old_home_cannot_be_cleaned(env, tmp_path):
    integration.install(env)
    with open(env.patch_file, "a", encoding="utf-8") as stream:
        stream.write(integration.BEGIN_MARK + "\n")
    other = moved_env(env, str(tmp_path / "other"))
    with pytest.raises(integration.PatchFileError):
        integration.install(other)
    state = json.loads(read(env.state_file))
    assert state["dsh_home"] == other.dsh_home
    assert state["left_behind"] == [env.dsh_home]
    assert len(our_rows(parsed(other.patch_file))) == 1
    with pytest.raises(integration.PatchFileError):
        integration.refresh(other)
    with open(env.patch_file, "w", encoding="utf-8") as stream:
        stream.write("[]\n")
    assert integration.refresh(other) == "refreshed"
    assert "left_behind" not in json.loads(read(env.state_file))
    assert integration.refresh(other) == "up to date"


def test_uninstall_removes_both_homes_after_failed_move(env, tmp_path):
    integration.install(env)
    with open(env.patch_file, "a", encoding="utf-8") as stream:
        stream.write(integration.BEGIN_MARK + "\n")
    other = moved_env(env, str(tmp_path / "other"))
    with pytest.raises(integration.PatchFileError):
        integration.install(other)
    with open(env.patch_file, "w", encoding="utf-8") as stream:
        stream.write("[]\n")
    integration.uninstall(other)
    assert not os.path.exists(env.state_file)
    assert not os.path.exists(other.patch_file) or not our_rows(parsed(other.patch_file))
    assert not os.path.exists(os.path.join(other.skill_dir, "SKILL.md"))


def test_update_note_survives_reinstall_at_same_version(env):
    with open(env.state_file, "w", encoding="utf-8") as stream:
        json.dump({"version": "0.0.9", "updated_at": 1}, stream)
    integration.install(env, now=1000)
    integration.install(env, now=1500)
    integration.install(env, now=1600)
    assert "0.0.9 -> " + VERSION in integration.update_note(env, "dsh", now=2000)


def test_refresh_restores_missing_skill_or_block(env):
    integration.install(env)
    os.remove(os.path.join(env.skill_dir, "SKILL.md"))
    assert integration.refresh(env) == "refreshed"
    assert integration.refresh(env) == "up to date"
    with open(env.patch_file, "w", encoding="utf-8") as stream:
        stream.write("[]\n")
    assert integration.refresh(env) == "refreshed"
    assert len(our_rows(parsed(env.patch_file))) == 1


def test_failed_skill_on_reinstall_keeps_the_block(env, monkeypatch):
    integration.install(env)
    before = read(env.patch_file)

    def broken(*args):
        raise OSError("denied")

    monkeypatch.setattr(skill, "write", broken)
    with pytest.raises(OSError):
        integration.install(env)
    assert read(env.patch_file) == before
    assert os.path.exists(env.state_file)


@pytest.mark.parametrize("params", [{}, {"clientInfo": None}, {"clientInfo": {"name": 5}}])
def test_mcp_instructions_without_client_name(env, monkeypatch, params):
    monkeypatch.setattr(integration, "detect", lambda: env)
    import asyncio
    message = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": params}
    result = asyncio.run(mcp.handle_message(None, message))["result"]
    assert result["instructions"] == mcp.INSTRUCTIONS


def test_disconnect_with_broken_old_home_still_disconnects(env, tmp_path):
    integration.install(env)
    with open(env.patch_file, "a", encoding="utf-8") as stream:
        stream.write(integration.BEGIN_MARK + "\n")
    other = moved_env(env, str(tmp_path / "other"))
    with pytest.raises(integration.PatchFileError):
        integration.install(other)
    with pytest.raises(integration.PatchFileError) as error:
        integration.uninstall(other)
    assert env.dsh_home in str(error.value)
    assert not os.path.exists(env.state_file)
    assert not os.path.exists(other.patch_file) or not our_rows(parsed(other.patch_file))
    assert integration.status(other)["installed"] is False


def test_second_move_removes_every_old_home(env, tmp_path):
    integration.install(env)
    with open(env.patch_file, "a", encoding="utf-8") as stream:
        stream.write(integration.BEGIN_MARK + "\n")
    second = moved_env(env, str(tmp_path / "second"))
    with pytest.raises(integration.PatchFileError):
        integration.install(second)
    with open(env.patch_file, "w", encoding="utf-8") as stream:
        stream.write("[]\n")
    third = moved_env(env, str(tmp_path / "third"))
    integration.install(third)
    assert not os.path.exists(second.patch_file) or not our_rows(parsed(second.patch_file))
    assert not os.path.exists(os.path.join(second.skill_dir, "SKILL.md"))
    assert "left_behind" not in json.loads(read(env.state_file))


def test_update_note_is_capped(env, monkeypatch):
    with open(env.state_file, "w", encoding="utf-8") as stream:
        json.dump({"version": "0.0.9", "updated_at": 1}, stream)
    integration.install(env, now=1000)
    monkeypatch.setattr(integration.changelog, "render", lambda entries: "x" * 20000)
    note = integration.update_note(env, "dsh", now=2000)
    assert len(note) == integration.NOTE_MAX_CHARS
