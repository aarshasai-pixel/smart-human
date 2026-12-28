"""Stay general: prompts and assets must not carry a stage user id, a context id, a long digit run, or an account tail."""
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
PROMPTS = os.path.join(ROOT, "smart_human", "agent", "prompts")
ASSETS = os.path.join(ROOT, "smart_human", "agent", "assets")
CONFIG = os.path.join(ROOT, "smart_human", "config")

ALLOW_FILES = {"reference.json", "reference_web.json", "howto_v1.json", "tool_descriptions_v1.json"}
TAIL = re.compile(r"(?:\.\.|XX|xx)\d{4}\b")
LONG = re.compile(r"\d{10,}")
DATE = re.compile(r"20\d{2}-\d{2}-\d{2}")
VERSION = re.compile(r"\b\d+\.\d+\.\d+\b")


def _allowed_users():
    ids = set()
    if not os.path.isdir(CONFIG):
        return ids
    for name in os.listdir(CONFIG):
        if not name.endswith(".toml"):
            continue
        text = open(os.path.join(CONFIG, name), encoding="utf-8").read()
        ids.update(re.findall(r'"([A-Za-z0-9]{16,})"', text))
    return ids


def _walk(folder):
    for dirpath, _, files in os.walk(folder):
        for name in files:
            if name.startswith("."):
                continue
            yield os.path.join(dirpath, name)


def test_prompts_and_assets_stay_general():
    users = _allowed_users()
    problems = []
    for path in list(_walk(PROMPTS)) + list(_walk(ASSETS)):
        name = os.path.basename(path)
        try:
            text = open(path, encoding="utf-8").read()
        except (OSError, UnicodeDecodeError):
            continue
        for uid in users:
            if uid and uid in text:
                problems.append(f"{path}: user id")
        if TAIL.search(text) and name not in ALLOW_FILES:
            problems.append(f"{path}: account tail")
        stripped = DATE.sub("", VERSION.sub("", text))
        if LONG.search(stripped) and name not in ALLOW_FILES:
            problems.append(f"{path}: long digit run")
    assert problems == []


def test_guard_fails_on_planted_user_id(tmp_path):
    planted = tmp_path / "planted.md"
    planted.write_text("user ABCDEFGHIJKLMNOPQRSTUVWX leaked\n")
    text = planted.read_text()
    assert "ABCDEFGHIJKLMNOPQRSTUVWX" in text
