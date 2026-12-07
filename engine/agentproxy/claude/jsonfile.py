import json
import os
import tempfile
import time

REPLACE_ATTEMPTS = 5
REPLACE_PAUSE_SECONDS = 0.05


class JsonFileError(Exception):
    pass


def real_path(path):
    return os.path.realpath(path)


def load(path, default):
    target = real_path(path)
    if not os.path.exists(target):
        return default
    try:
        with open(target, encoding="utf-8-sig") as stream:
            text = stream.read()
    except (OSError, UnicodeDecodeError) as error:
        raise JsonFileError("{0}: {1}".format(path, error))
    if not text.strip():
        return default
    try:
        return json.loads(text)
    except ValueError as error:
        raise JsonFileError("{0} is not valid JSON ({1}); left untouched".format(path, error))


def save(path, data):
    save_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def save_text(path, text):
    target = real_path(path)
    directory = os.path.dirname(target)
    os.makedirs(directory, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=".agentproxy-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
        _replace(temporary, target)
    except BaseException:
        if os.path.exists(temporary):
            os.remove(temporary)
        raise


def _replace(source, target):
    for attempt in range(REPLACE_ATTEMPTS):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(REPLACE_PAUSE_SECONDS)
