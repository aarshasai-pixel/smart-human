"""Institution-name normalisation for T4 source typing.

Copied in spirit from profile-pipeline `profile_v3_registry/normalise.py` `normalise_name`. That file was not in
this workspace or in a local instinct-ai-profile-pipeline checkout on 21 Dec 2026, so this is a local stand-in:
lowercase, drop punctuation, collapse whitespace. Replace it with the pipeline function when the directory owner
provides the file.
"""
import re


def normalise_name(s):
    s = str(s or "").lower()
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()
