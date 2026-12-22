"""facts_v1:gs://... copies the user's folder to a local cache once. The bucket is faked with the local store."""
import os

from smart_human.agent import sources
from smart_human.agent.core import store as store_mod


def test_gs_source_is_copied_once_and_read(tmp_path, monkeypatch, test01):
    bucket = test01 if isinstance(test01, str) else str(getattr(test01, "folder", test01))
    monkeypatch.setenv("AGENT_SOURCE_CACHE", str(tmp_path / "cache"))
    opened = []
    real = store_mod.open_store

    def fake(uri):
        opened.append(uri)
        return real(bucket) if uri.startswith("gs://") else real(uri)

    monkeypatch.setattr(store_mod, "open_store", fake)
    src = sources.open_source("facts_v1:gs://stage-bucket/users/TEST01", "TEST01")
    assert src.is_fixture and src.profile_md()
    again = sources.open_source("facts_v1:gs://stage-bucket/users/TEST01", "TEST01")
    assert again.folder == src.folder and len(opened) == 1          # second open reuses the cache
    assert os.path.exists(os.path.join(src.folder, "n9/profile_v1.1.md"))
    assert not [d for d in os.listdir(tmp_path / "cache") if d.startswith(".copy-")]


def test_gs_source_without_files_is_an_error(tmp_path, monkeypatch):
    import pytest
    monkeypatch.setenv("AGENT_SOURCE_CACHE", str(tmp_path / "cache"))
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setattr(store_mod, "open_store", lambda uri: store_mod.LocalStore(str(empty)))
    with pytest.raises(FileNotFoundError):
        sources.open_source("facts_v1:gs://stage-bucket/none", "TEST01")
