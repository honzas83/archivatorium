import json
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

import pytest

from archivatorium.services import provenance
from archivatorium.utils.metadata import read_lineage, stringify_frontmatter


def record(root: Path) -> str:
    return provenance.Invocation("clean", root, {"width": 80}).persist()


def test_collision_and_shared_invocation(tmp_path, monkeypatch):
    ids = iter(("000000000001", "000000000001", "000000000002"))
    monkeypatch.setattr(provenance, "token_hex", lambda _: next(ids))
    assert record(tmp_path) == "000000000001"
    log = tmp_path / "manifest.jsonl"
    original = log.read_bytes()
    invocation = provenance.Invocation("clean", tmp_path, {})
    with ThreadPoolExecutor(4) as pool:
        assert set(pool.map(lambda _: invocation.persist(), range(8))) == {"000000000002"}
    assert log.read_bytes().startswith(original)
    assert len(log.read_text().splitlines()) == 2


def test_competing_processes(tmp_path):
    with ProcessPoolExecutor(3) as pool:
        ids = list(pool.map(record, [tmp_path] * 6))
    entries = provenance.parse_manifest((tmp_path / "manifest.jsonl").read_bytes(), "test")
    assert len(set(ids)) == len(entries) == 6


def test_publication_failure_is_sticky(tmp_path, monkeypatch):
    invocation = provenance.Invocation("clean", tmp_path, {})

    def fail(*args):
        raise OSError("test failure")

    with monkeypatch.context() as patch:
        patch.setattr(provenance, "atomic_publish", fail)
        with pytest.raises(provenance.ProvenanceError):
            invocation.persist()
    with pytest.raises(provenance.ProvenanceError):
        invocation.persist()
    assert not (tmp_path / "manifest.jsonl").exists()


def test_schema_redaction_and_lineage(tmp_path):
    invocation = provenance.Invocation(
        "ocr", tmp_path, {"password": "unlisted", "host": "https://u:pw@example.org/a?q=s"}
    )
    invocation.secrets = ("known-secret",)
    invocation.settings["example"] = ["known-secret"]
    invocation.model = {
        "provider": "ollama",
        "requested_model_id": "m",
        "served_model_id": None,
        "identity_source": None,
    }
    invocation.observe_model("resolved")
    invocation.persist()
    raw = (tmp_path / "manifest.jsonl").read_bytes()
    assert b"unlisted" not in raw and b"known-secret" not in raw and b"q=s" not in raw
    entry = json.loads(raw)
    assert entry["model"]["served_model_id"] == "resolved"
    with pytest.raises(provenance.ProvenanceError):
        invocation.observe_model("different")
    entry["schema_version"] = True
    with pytest.raises(provenance.ProvenanceError, match="test:1"):
        provenance.parse_manifest(json.dumps(entry).encode(), "test")
    assert read_lineage(stringify_frontmatter({"manifest_ref": ["000000000001"]})) == [
        "000000000001"
    ]
    assert read_lineage("---\n\n# Page 1\n\nkey: value\n\n---\n\n# Page 2\n") == []
    with pytest.raises(ValueError):
        read_lineage("---\nmanifest_ref: abc\n---\n")
