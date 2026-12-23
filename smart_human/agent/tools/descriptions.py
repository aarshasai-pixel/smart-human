"""Shared tool descriptions (assets/tool_descriptions_v1.json).

platform_seed, the OpenAPI generator and local Gemini function declarations all read this file, so Cursor and
staging give the model the same tool text. Each description states the input and output contract.
"""
import json
import os

ASSET = "tool_descriptions_v1.json"
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATH = os.path.join(HERE, "assets", ASSET)


class DescriptionError(Exception):
    pass


def load(path=PATH):
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    tools = doc.get("tools") if isinstance(doc, dict) else None
    if not isinstance(tools, dict) or not tools:
        raise DescriptionError(f"{path} has no tools object")
    out = {}
    for name, text in tools.items():
        if not isinstance(text, str) or not text.strip():
            raise DescriptionError(f"{path}: {name} has an empty description")
        out[name] = text.strip()
    return out


def apply(reg, descriptions=None):
    """Overwrite every registry spec's description from the shared asset. Missing names fail."""
    descriptions = descriptions if descriptions is not None else load()
    missing = [n for n in reg.specs if n not in descriptions]
    extra = [n for n in descriptions if n not in reg.specs]
    if missing or extra:
        raise DescriptionError(
            "tool_descriptions_v1.json does not match the registry: "
            + (f"missing {', '.join(missing)}" if missing else "")
            + ("; " if missing and extra else "")
            + (f"unknown {', '.join(extra)}" if extra else ""))
    for name, spec in reg.specs.items():
        spec.description = descriptions[name]
    return reg
