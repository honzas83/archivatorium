import json

from click.testing import CliRunner

from archivatorium.cli import cli
from archivatorium.services import provenance


def test_clean_invocations_are_recorded_before_markdown(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    (source / "record.md").write_text("These three words will wrap.\n")
    output = tmp_path / "output"
    filter_file = tmp_path / "filter.txt"
    filter_file.write_bytes(b"Unrelated phrase\r\n")
    actual_publish = provenance.atomic_publish
    ids = []

    def observe(path, payload):
        if path.suffix == ".md":
            entries = [
                json.loads(line) for line in (output / "manifest.jsonl").read_text().splitlines()
            ]
            assert entries[-1]["command_id"].encode() in payload
            assert entries[-1]["config_files"][0]["sha256"] == provenance.digest(
                filter_file.read_bytes()
            )
            assert entries[-1]["settings"]["width"] == 10
            ids.append(entries[-1]["command_id"])
        actual_publish(path, payload)

    monkeypatch.setattr(provenance, "atomic_publish", observe)
    params = ["clean", str(source), str(output), "--width", "10", "--filter-file", str(filter_file)]
    for _ in range(2):
        result = CliRunner().invoke(cli, params)
        assert result.exit_code == 0, result.output
    assert len(set(ids)) == 2


def test_failed_manifest_withholds_markdown(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    (source / "record.md").write_text("These three words will wrap.\n")
    output = tmp_path / "output"

    def fail(path, payload):
        assert path.name == "manifest.jsonl"
        raise OSError("test I/O failure")

    monkeypatch.setattr(provenance, "atomic_publish", fail)
    result = CliRunner().invoke(cli, ["clean", str(source), str(output), "--width", "10"])
    assert result.exit_code != 0
    assert "Could not persist invocation" in result.output
    assert not (output / "record.md").exists()


def test_clean_unchanged_copy_and_reserved_report(tmp_path):
    source, output = tmp_path / "source", tmp_path / "output"
    source.mkdir()
    content = b"---\nmanifest_ref: ['000000000001']\n---\nAlready clean.\n"
    (source / "record.md").write_bytes(content)
    runner = CliRunner()
    cmd = ["clean", str(source), str(output)]
    assert runner.invoke(cli, cmd).exit_code == 0
    assert (output / "record.md").read_bytes() == content
    log = output / "manifest.jsonl"
    before = log.read_bytes()
    result = runner.invoke(cli, [*cmd, "--frequency-file", "manifest.jsonl", "--dry-run"])
    assert result.exit_code == 2
    assert log.read_bytes() == before


def test_shared_manifest_flag_overrides_environment_and_dry_run_writes_no_manifest(tmp_path):
    source, output, shared, environment = [
        tmp_path / name for name in ("source", "output", "shared", "environment")
    ]
    source.mkdir()
    (source / "doc.md").write_text("This line will wrap at ten columns.\n")
    runner = CliRunner()
    args = ["clean", str(source), str(output), "--width", "10", "--manifest-dir", str(shared)]
    env = {"ARCHIVATORIUM_MANIFEST_DIR": str(environment)}

    dry_run = runner.invoke(cli, [*args, "--dry-run"], env=env)
    assert dry_run.exit_code == 0, dry_run.output
    assert not shared.exists()
    result = runner.invoke(cli, args, env=env)
    assert result.exit_code == 0, result.output
    entry = json.loads((shared / "manifest.jsonl").read_text())
    assert entry["outputs"]["root"] == str(output)
    assert entry["arguments"]["manifest_dir"] == str(shared)
    assert not (output / "manifest.jsonl").exists()
    assert not environment.exists()


def test_einfra_served_identity_in_complete_and_streamed_responses():
    from types import SimpleNamespace

    import pytest

    from archivatorium.services.einfra_client import EinfraTransport
    from archivatorium.services.llm_client import LLMError

    choice = SimpleNamespace(
        message=SimpleNamespace(content="transcript"),
        delta=SimpleNamespace(content="transcript"),
        finish_reason="stop",
    )
    reply = SimpleNamespace(model="deployed-version", choices=[choice])
    complete = EinfraTransport._parse_complete_response(reply, "configured-alias")
    incremental = EinfraTransport._parse_stream([reply], "configured-alias")
    assert complete.served_model_id == incremental.served_model_id == "deployed-version"
    different = SimpleNamespace(model="other-version", choices=[])
    with pytest.raises(LLMError, match="Inconsistent stream model identity"):
        EinfraTransport._parse_stream([reply, different], "configured-alias")
