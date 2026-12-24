import os

import pytest

from agentproxy.firewall import (ALLOWED, BLOCKED, DECLINED, MISSING, RULE_NAME, Firewall, FirewallError, judge,
                                 parse_rule, permission_command, read_rules)

ENGINE = r"C:\Users\user\AppData\Local\Programs\AgentProxy\runtime\python\python.exe"
OURS = ("v2.33|Action=Allow|Active=TRUE|Dir=In|Protocol=6|Profile=Private|RA4=LocalSubnet|RA6=LocalSubnet|App=" + ENGINE
        + "|Name=AgentProxy Wi-Fi|")
POPUP = "v2.10|Action={0}|Active=TRUE|Dir=In|Protocol=6|Profile=Private|Profile=Public|App={1}|Name=Python|Defer=User|"


def verdict(*texts):
    return judge([parse_rule(text) for text in texts], ENGINE)


def test_our_rule_lets_the_engine_in():
    assert verdict(OURS) == (ALLOWED, None)
    assert verdict(OURS.replace(ENGINE, ENGINE.upper())) == (ALLOWED, None)


def test_broad_rule_made_by_the_windows_prompt_is_enough():
    assert verdict(POPUP.format("Allow", ENGINE)) == (ALLOWED, None)


def test_blocking_rule_wins_and_is_named():
    assert verdict(OURS, POPUP.format("Block", ENGINE)) == (BLOCKED, "Python")


@pytest.mark.parametrize("text", [
    OURS.replace("Active=TRUE", "Active=FALSE"),
    OURS.replace("Dir=In", "Dir=Out"),
    OURS.replace("Protocol=6", "Protocol=17"),
    OURS.replace("Profile=Private", "Profile=Public"),
    OURS.replace(ENGINE, r"D:\other\python.exe"),
    OURS.replace("RA4=LocalSubnet", "RA4=10.0.0.5"),
    OURS.replace("Protocol=6|", "Protocol=6|LPort=8080|"),
    "v2.33|broken",
])
def test_other_rules_do_not_let_the_engine_in(text):
    assert verdict(text) == (MISSING, None)


def test_blocking_rule_of_another_program_or_profile_does_not_matter():
    other = POPUP.format("Block", r"D:\other\python.exe")
    public = POPUP.format("Block", ENGINE).replace("Profile=Private|", "")
    assert verdict(OURS, other, public) == (ALLOWED, None)


def test_permission_command_adds_one_narrow_rule_through_system_programs():
    program, parameters = permission_command(ENGINE)
    system = os.path.join(os.environ["SystemRoot"], "System32")
    assert program == os.path.join(system, "cmd.exe")
    assert parameters.count(os.path.join(system, "netsh.exe")) == 2
    assert 'delete rule name="{0}"'.format(RULE_NAME) in parameters
    for part in ("dir=in", "action=allow", "profile=private", "protocol=tcp", "remoteip=localsubnet",
                 'program="{0}"'.format(ENGINE)):
        assert part in parameters


@pytest.mark.parametrize("program", ['C:\\a" & calc & "\\python.exe', r"C:\%TEMP%\python.exe"])
def test_permission_command_refuses_a_path_that_breaks_the_command_line(program):
    with pytest.raises(FirewallError):
        permission_command(program)


class Prompt:
    def __init__(self, accept=True, adds=True):
        self.accept = accept
        self.adds = adds
        self.calls = 0
        self.rules = []

    def elevate(self, program, parameters):
        self.calls += 1
        if self.accept and self.adds:
            self.rules.append(parse_rule(OURS))
        return self.accept


def firewall(tmp_path, prompt, enabled=True):
    made = Firewall(str(tmp_path), rules=lambda: prompt.rules, enabled=lambda: enabled, elevate=prompt.elevate)
    made.program = ENGINE
    return made


def test_permission_is_asked_only_while_the_rule_is_missing(tmp_path):
    prompt = Prompt()
    wall = firewall(tmp_path, prompt)
    assert wall.view() == MISSING
    assert wall.request() == ALLOWED and wall.request() == ALLOWED
    assert prompt.calls == 1 and wall.view() == ALLOWED


def test_declined_prompt_is_not_repeated_until_the_user_asks(tmp_path):
    prompt = Prompt(accept=False)
    wall = firewall(tmp_path, prompt)
    assert wall.request() == DECLINED
    assert firewall(tmp_path, prompt).request() == DECLINED and prompt.calls == 1
    assert wall.view() == DECLINED
    prompt.accept = True
    assert wall.request(again=True) == ALLOWED
    assert not wall.declined()


def test_netsh_that_added_nothing_is_not_a_success(tmp_path):
    assert firewall(tmp_path, Prompt(adds=False)).request() == MISSING


def test_blocked_engine_is_not_asked_about(tmp_path):
    prompt = Prompt()
    prompt.rules = [parse_rule(POPUP.format("Block", ENGINE))]
    assert firewall(tmp_path, prompt).request() == BLOCKED and prompt.calls == 0


def test_switched_off_firewall_needs_no_rule(tmp_path):
    assert firewall(tmp_path, Prompt(), enabled=False).view() == ALLOWED


def test_own_rule_is_removed_and_other_rules_do_not_matter(tmp_path):
    prompt = Prompt()
    wall = firewall(tmp_path, prompt)
    prompt.rules = [parse_rule(POPUP.format("Allow", ENGINE))]
    assert wall.remove() is True and prompt.calls == 0
    prompt.rules.append(parse_rule(OURS.replace(ENGINE, r"E:\moved\python.exe")))
    commands = []

    def elevate(program, parameters):
        commands.append((program, parameters))
        prompt.rules.pop()
        return True
    wall.elevate = elevate
    assert wall.remove() is True
    assert commands == [(os.path.join(os.environ["SystemRoot"], "System32", "netsh.exe"),
                         'advfirewall firewall delete rule name="AgentProxy Wi-Fi"')]


def test_declined_removal_is_reported(tmp_path):
    prompt = Prompt(accept=False)
    prompt.rules = [parse_rule(OURS)]
    assert firewall(tmp_path, prompt).remove() is False


def test_unreadable_rules_count_as_missing(tmp_path):
    def broken():
        raise OSError("denied")
    assert Firewall(str(tmp_path), rules=broken, enabled=lambda: True).state() == (MISSING, None)


def test_rules_of_this_windows_are_readable_without_rights():
    rules = read_rules()
    assert rules and any("Action" in rule for rule in rules)
