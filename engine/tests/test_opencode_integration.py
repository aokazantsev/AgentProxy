import json
import os
import subprocess

import pytest

from agentproxy import VERSION, cli, skill
from agentproxy.claude.jsonfile import JsonFileError
from agentproxy.opencode import integration


@pytest.fixture
def env(tmp_path):
    config_dir = tmp_path / "opencode"
    config_dir.mkdir()
    install_dir = tmp_path / "install"
    install_dir.mkdir()
    (install_dir / "CHANGELOG.md").write_text(
        "# Changelog\n\n## {0} — 2026-12-03\n- opencode support\n\n## 0.0.9 — 2026-10-01\n- old\n".format(VERSION),
        encoding="utf-8")
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    return integration.Environment(config_dir=str(config_dir), data_dir=str(data_dir), install_dir=str(install_dir),
                                   proxy_port=8890, api_port=8891)


USER_CONFIG = (
    "{\n"
    "  \"model\": \"bankilitellm/deepseek-v4.1-flash\",\n"
    "  \"mcp\": { \"servers\": { \"other\": { \"type\": \"remote\", \"url\": \"http://127.0.0.1:1/mcp\" } } }\n"
    "}\n"
)


def read(path):
    with open(path, encoding="utf-8") as stream:
        return stream.read()


def test_install_creates_server_skill_and_state(env):
    state = integration.install(env, now=100)
    data = json.loads(read(env.config_file))
    assert data["mcp"]["servers"]["agentproxy"] == {"type": "remote", "url": "http://127.0.0.1:8891/mcp", "oauth": False}
    text = read(os.path.join(env.skill_dir, "SKILL.md"))
    assert "{{" not in text and os.path.join(env.skill_dir, "rules.md") in text
    assert state["version"] == VERSION
    assert integration.status(env) == {"installed": True, "present": True, "version": VERSION, "mcp": True,
                                       "skill": True, "config_dir": env.config_dir}


def test_install_keeps_user_entries_and_never_touches_jsonc(env):
    jsonc = os.path.join(env.config_dir, "opencode.jsonc")
    with open(jsonc, "w", encoding="utf-8") as stream:
        stream.write("{\n  // user comment\n  \"model\": \"x\"\n}\n")
    with open(env.config_file, "w", encoding="utf-8") as stream:
        stream.write(USER_CONFIG)
    integration.install(env)
    data = json.loads(read(env.config_file))
    assert data["model"] == "bankilitellm/deepseek-v4.1-flash"
    assert "other" in data["mcp"]["servers"] and "agentproxy" in data["mcp"]["servers"]
    assert read(jsonc) == "{\n  // user comment\n  \"model\": \"x\"\n}\n"
    integration.install(env)
    assert json.loads(read(env.config_file)) == data
    assert integration.uninstall(env) == {"mcp": True, "skill": True}
    assert json.loads(read(env.config_file)) == json.loads(USER_CONFIG)
    assert not os.path.exists(env.skill_dir)
    assert read(jsonc) == "{\n  // user comment\n  \"model\": \"x\"\n}\n"


def test_uninstall_removes_file_it_created(env):
    integration.install(env)
    assert integration.uninstall(env)["mcp"] is True
    assert not os.path.exists(env.config_file)


def test_uninstall_keeps_a_preexisting_empty_file(env):
    with open(env.config_file, "w", encoding="utf-8") as stream:
        stream.write("{}\n")
    integration.install(env)
    integration.uninstall(env)
    assert os.path.exists(env.config_file)
    assert json.loads(read(env.config_file)) == {}


def test_uninstall_keeps_foreign_file_when_skill_folder_present(env):
    integration.install(env)
    with open(os.path.join(env.skill_dir, "notes.md"), "w", encoding="utf-8") as stream:
        stream.write("mine")
    assert integration.uninstall(env)["skill"] is True
    assert sorted(os.listdir(env.skill_dir)) == ["notes.md"]


@pytest.mark.parametrize("content", ["{\"mcp\": []}\n", "{\"mcp\": {\"servers\": 5}}\n", "[1, 2]\n", "{broken"])
def test_unusual_config_is_left_untouched(env, content):
    with open(env.config_file, "w", encoding="utf-8") as stream:
        stream.write(content)
    with pytest.raises(JsonFileError):
        integration.install(env)
    assert read(env.config_file) == content
    assert not os.path.exists(env.state_file)


def test_install_refuses_without_opencode(tmp_path, env):
    missing = integration.Environment(config_dir=str(tmp_path / "none"), data_dir=env.data_dir,
                                      install_dir=env.install_dir, proxy_port=1, api_port=2)
    with pytest.raises(integration.ConfigFileError):
        integration.install(missing)
    assert not os.path.exists(missing.config_dir)
    assert integration.status(missing)["present"] is False


def test_status_survives_config_that_is_not_utf8(env):
    with open(env.config_file, "wb") as stream:
        stream.write(b"{\"mcp\": \"\xff\xfe\"}")
    assert integration.status(env)["mcp"] is False


def test_port_change_is_seen_and_refreshed(env):
    integration.install(env)
    moved = integration.Environment(config_dir=env.config_dir, data_dir=env.data_dir, install_dir=env.install_dir,
                                    proxy_port=9990, api_port=9991)
    assert integration.status(moved)["mcp"] is False
    assert integration.status(moved)["skill"] is False
    assert integration.refresh(moved) == "refreshed"
    data = json.loads(read(env.config_file))
    assert data["mcp"]["servers"]["agentproxy"]["url"] == "http://127.0.0.1:9991/mcp"
    assert integration.refresh(moved) == "up to date"


def test_refresh_does_nothing_when_not_connected(env):
    assert integration.refresh(env) == "not installed"
    assert not os.path.exists(env.config_file)


def moved_env(env, directory):
    os.makedirs(directory)
    return integration.Environment(config_dir=directory, data_dir=env.data_dir, install_dir=env.install_dir,
                                   proxy_port=env.proxy_port, api_port=env.api_port)


def test_reconnect_moves_to_the_new_dir(env, tmp_path):
    integration.install(env)
    other = moved_env(env, str(tmp_path / "other"))
    assert integration.status(other)["mcp"] is False
    assert integration.refresh(other) == "refreshed"
    assert not os.path.exists(env.config_file)
    assert json.loads(read(other.config_file))["mcp"]["servers"]["agentproxy"]["url"] == "http://127.0.0.1:8891/mcp"
    assert json.loads(read(env.state_file))["config_dir"] == other.config_dir
    assert integration.refresh(other) == "up to date"


def test_uninstall_uses_the_remembered_dir(env, tmp_path):
    integration.install(env)
    assert json.loads(read(env.state_file))["config_dir"] == env.config_dir
    other = moved_env(env, str(tmp_path / "other"))
    integration.uninstall(other)
    assert not os.path.exists(env.state_file)
    assert not os.path.exists(env.config_file)
    assert not os.path.exists(env.skill_dir)


def test_move_keeps_new_state_when_old_dir_cannot_be_cleaned(env, tmp_path):
    integration.install(env)
    with open(env.config_file, "w", encoding="utf-8") as stream:
        stream.write("{broken")
    other = moved_env(env, str(tmp_path / "other"))
    with pytest.raises(JsonFileError):
        integration.install(other)
    state = json.loads(read(env.state_file))
    assert state["config_dir"] == other.config_dir
    assert state["left_behind"] == [{"dir": env.config_dir, "created": True}]
    with pytest.raises(JsonFileError):
        integration.refresh(other)
    with open(env.config_file, "w", encoding="utf-8") as stream:
        stream.write("{}\n")
    assert integration.refresh(other) == "refreshed"
    assert "left_behind" not in json.loads(read(env.state_file))


def test_move_does_not_delete_a_preexisting_file_in_the_new_dir(env, tmp_path):
    integration.install(env)
    assert json.loads(read(env.state_file))["created_file"] is True
    other = moved_env(env, str(tmp_path / "other"))
    with open(other.config_file, "w", encoding="utf-8") as stream:
        stream.write("{}\n")
    integration.install(other)
    assert json.loads(read(env.state_file))["created_file"] is False
    integration.uninstall(other)
    assert os.path.exists(other.config_file)
    assert json.loads(read(other.config_file)) == {}


def test_old_dir_flag_is_kept_when_the_move_cannot_clean_it(env, tmp_path):
    with open(env.config_file, "w", encoding="utf-8") as stream:
        stream.write("{}\n")
    integration.install(env)
    assert json.loads(read(env.state_file))["created_file"] is False
    with open(env.config_file, "w", encoding="utf-8") as stream:
        stream.write("{broken")
    other = moved_env(env, str(tmp_path / "other"))
    with pytest.raises(JsonFileError):
        integration.install(other)
    assert json.loads(read(env.state_file))["left_behind"] == [{"dir": env.config_dir, "created": False}]
    with open(env.config_file, "w", encoding="utf-8") as stream:
        stream.write("{}\n")
    integration.refresh(other)
    assert os.path.exists(env.config_file)
    assert json.loads(read(env.config_file)) == {}


def test_disconnect_with_a_broken_old_dir_still_disconnects(env, tmp_path):
    integration.install(env)
    with open(env.config_file, "w", encoding="utf-8") as stream:
        stream.write("{broken")
    other = moved_env(env, str(tmp_path / "other"))
    with pytest.raises(JsonFileError):
        integration.install(other)
    with pytest.raises(JsonFileError) as error:
        integration.uninstall(other)
    assert env.config_dir in str(error.value)
    assert not os.path.exists(env.state_file)
    assert not os.path.exists(other.config_file)
    assert integration.status(other)["installed"] is False


def test_created_file_flag_true_after_reappearing_file(env):
    with open(env.config_file, "w", encoding="utf-8") as stream:
        stream.write("{}\n")
    integration.install(env)
    assert json.loads(read(env.state_file))["created_file"] is False
    os.remove(env.config_file)
    integration.install(env)
    assert os.path.exists(env.config_file)
    assert json.loads(read(env.state_file))["created_file"] is True
    integration.uninstall(env)
    assert not os.path.exists(env.config_file)


def test_preexisting_file_is_kept_when_only_ours_were_in_it(env):
    with open(env.config_file, "w", encoding="utf-8") as stream:
        stream.write("{\"mcp\":{\"servers\":{\"agentproxy\":{\"type\":\"remote\",\"url\":\"http://127.0.0.1:8891/mcp\"}}}}\n")
    integration.install(env)
    assert json.loads(read(env.state_file))["created_file"] is False
    integration.uninstall(env)
    assert os.path.exists(env.config_file)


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


def test_uninstall_leaves_a_linked_skill_alone(env, tmp_path):
    target = tmp_path / "linked"
    target.mkdir()
    os.makedirs(os.path.dirname(env.skill_dir))
    subprocess.run(["cmd", "/c", "mklink", "/J", env.skill_dir, str(target)], check=True, capture_output=True)
    assert integration.uninstall(env) == {"mcp": False, "skill": False}
    assert skill.is_link(env.skill_dir)


def test_shared_skills_folder_is_neither_written_nor_removed(env, tmp_path):
    shared = tmp_path / "shared-skills"
    (shared / "agentproxy").mkdir(parents=True)
    (shared / "agentproxy" / "SKILL.md").write_text("claude copy", encoding="utf-8")
    subprocess.run(["cmd", "/c", "mklink", "/J", os.path.join(env.config_dir, "skills"), str(shared)],
                   check=True, capture_output=True)
    assert skill.shared(env.skill_dir)
    integration.install(env)
    assert (shared / "agentproxy" / "SKILL.md").read_text(encoding="utf-8") == "claude copy"
    assert integration.status(env)["skill"] is True
    assert integration.uninstall(env)["skill"] is False
    assert (shared / "agentproxy" / "SKILL.md").exists()


def test_shared_skills_folder_without_skill_is_refused(env, tmp_path):
    shared = tmp_path / "empty-skills"
    shared.mkdir()
    subprocess.run(["cmd", "/c", "mklink", "/J", os.path.join(env.config_dir, "skills"), str(shared)],
                   check=True, capture_output=True)
    with pytest.raises(integration.ConfigFileError):
        integration.install(env)
    assert not os.path.exists(env.config_file)
    assert not os.path.exists(env.state_file)


def test_failed_skill_rolls_back_the_server(env, monkeypatch):
    with open(env.config_file, "w", encoding="utf-8") as stream:
        stream.write(USER_CONFIG)

    def broken(*args):
        raise OSError("denied")

    monkeypatch.setattr(skill, "write", broken)
    with pytest.raises(OSError):
        integration.install(env)
    assert json.loads(read(env.config_file)) == json.loads(USER_CONFIG)
    assert not os.path.exists(env.state_file)


def test_failed_skill_on_created_file_removes_it(env, monkeypatch):
    def broken(*args):
        raise OSError("denied")

    monkeypatch.setattr(skill, "write", broken)
    with pytest.raises(OSError):
        integration.install(env)
    assert not os.path.exists(env.config_file)
    assert not os.path.exists(env.state_file)


def test_update_note_for_opencode_only(env):
    with open(env.state_file, "w", encoding="utf-8") as stream:
        json.dump({"version": "0.0.9", "updated_at": 1}, stream)
    integration.install(env, now=1000)
    note = integration.update_note(env, "opencode", now=2000)
    assert "0.0.9 -> " + VERSION in note and "opencode support" in note and "- old" not in note
    assert integration.update_note(env, integration.CLAUDE_CLIENT, now=2000) == ""
    assert integration.update_note(env, "opencode", now=1000 + 4 * 24 * 3600) == ""


def test_update_note_reaches_mcp_instructions(env, monkeypatch):
    from agentproxy import mcp
    monkeypatch.setattr(integration, "detect", lambda: env)
    monkeypatch.setattr(integration, "update_note", lambda environment, name, now=None: "NOTE " + str(name))
    import asyncio
    message = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"clientInfo": {"name": "opencode"}}}
    result = asyncio.run(mcp.handle_message(None, message))["result"]
    assert result["instructions"] == mcp.INSTRUCTIONS + "\n\nNOTE opencode"


def test_cli_opencode_commands(env, monkeypatch, capsys):
    monkeypatch.setattr(integration, "detect", lambda: env)
    monkeypatch.setenv("AGENTPROXY_DATA_DIR", env.data_dir)
    monkeypatch.setattr(cli.logs, "setup", lambda *args, **kwargs: None)
    assert cli.main(["opencode", "install"]) == cli.EXIT_OK
    assert json.loads(capsys.readouterr().out)["version"] == VERSION
    assert cli.main(["opencode", "status"]) == cli.EXIT_OK
    assert json.loads(capsys.readouterr().out)["mcp"] is True
    with open(env.config_file, "w", encoding="utf-8") as stream:
        stream.write("{\"mcp\": []}\n")
    assert cli.main(["opencode", "install"]) == cli.EXIT_FAILED
    assert "left untouched" in json.loads(capsys.readouterr().out)["error"]
    assert cli.main(["opencode", "uninstall"]) == cli.EXIT_OK
    capsys.readouterr()


def test_update_note_is_capped(env, monkeypatch):
    with open(env.state_file, "w", encoding="utf-8") as stream:
        json.dump({"version": "0.0.9", "updated_at": 1}, stream)
    integration.install(env, now=1000)
    monkeypatch.setattr(integration.changelog, "render", lambda entries: "x" * 20000)
    note = integration.update_note(env, "opencode", now=2000)
    assert len(note) == integration.NOTE_MAX_CHARS
