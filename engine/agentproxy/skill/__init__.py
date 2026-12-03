import os

from .. import VERSION
from ..claude import jsonfile

SKILL_NAME = "agentproxy"
SKILL_FILES = ("SKILL.md", "rules.md")
TEMPLATE_DIR = os.path.dirname(os.path.abspath(__file__))


def placeholders(proxy_port, api_port, data_dir, install_dir, skill_dir):
    return {
        "{{VERSION}}": VERSION, "{{PROXY_PORT}}": str(proxy_port), "{{API_PORT}}": str(api_port),
        "{{DATA_DIR}}": data_dir, "{{INSTALL_DIR}}": install_dir, "{{SKILL_DIR}}": skill_dir,
    }


def render(template_dir, name, values):
    with open(os.path.join(template_dir, name), encoding="utf-8") as stream:
        text = stream.read()
    for key, value in values.items():
        text = text.replace(key, value)
    return text


def is_link(path):
    return os.path.islink(path) or os.path.isjunction(path)


def unlink(path):
    try:
        os.unlink(path)
    except (IsADirectoryError, PermissionError):
        os.rmdir(path)


def shared(path):
    parent = os.path.dirname(path)
    expected = os.path.join(os.path.realpath(os.path.dirname(parent)), os.path.basename(parent), os.path.basename(path))
    return os.path.normcase(os.path.realpath(path)) != os.path.normcase(expected)


def remove_dir(path):
    if is_link(path) or not os.path.isdir(path):
        return False
    for name in SKILL_FILES:
        target = os.path.join(path, name)
        if os.path.isfile(target):
            os.remove(target)
    try:
        os.rmdir(path)
    except OSError:
        pass
    return True


def write(skill_dir, texts):
    for name in reversed(SKILL_FILES):
        jsonfile.save_text(os.path.join(skill_dir, name), texts[name])


def matches(skill_dir, texts):
    for name in SKILL_FILES:
        try:
            with open(os.path.join(skill_dir, name), encoding="utf-8") as stream:
                if stream.read() != texts[name]:
                    return False
        except (OSError, ValueError):
            return False
    return True
