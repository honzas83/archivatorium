import json

from click.testing import CliRunner

from archivatorium.cli import cli
from archivatorium.services.provenance import Invocation
from archivatorium.utils.metadata import stringify_frontmatter


def test_collect_identical_copies_and_report_release_errors(tmp_path):
    root, first, second = [tmp_path / name for name in ("vault", "job1", "job2")]
    root.mkdir()
    a, b = [Invocation("clean", path, {}).persist() for path in (first, second)]
    first_log, second_log = [path / "manifest.jsonl" for path in (first, second)]
    duplicate = tmp_path / "duplicate.jsonl"
    duplicate.write_text(json.dumps(json.loads(first_log.read_text()), sort_keys=True) + "\n")
    ref = root / "record.md"
    ref.write_text(stringify_frontmatter({"manifest_ref": [a, b]}))
    (root / "legacy.md").write_text("Legacy text")
    runner = CliRunner()
    merge = ["manifest", "merge", str(root), str(first_log), str(second_log), str(duplicate)]
    result = runner.invoke(cli, merge)
    assert result.exit_code == 0, (result.output, result.exception)
    log = root / "manifest.jsonl"
    previous = log.read_bytes()
    assert [json.loads(line)["command_id"] for line in previous.splitlines()] == [a, b]
    assert runner.invoke(cli, merge).exit_code == 0
    assert runner.invoke(cli, ["manifest", "verify", str(root)]).exit_code == 0

    conflict = json.loads(first_log.read_text())
    conflict["settings"]["changed"] = True
    duplicate.write_text(json.dumps(conflict) + "\n")
    absent = "999999999999"
    nested = root / "sub"
    nested.mkdir()
    (nested / "missing.md").write_text(stringify_frontmatter({"manifest_ref": [a, absent]}))
    result = runner.invoke(cli, merge)
    assert result.exit_code == 1
    for fragment in (a, f"{first_log}:1", f"{duplicate}:1", "record.md", "sub/missing.md", absent):
        assert fragment in result.output
    assert log.read_bytes() == previous


def test_verify_rejects_duplicate_nested_and_malformed(tmp_path):
    root = tmp_path / "vault"
    identifier = Invocation("interlink", root, {}).persist()
    log = root / "manifest.jsonl"
    log.write_bytes(log.read_bytes() * 2 + b"{}\n")
    nested = root / "nested"
    nested.mkdir()
    (nested / "manifest.jsonl").touch()
    (nested / "bad.md").write_text("---\nmanifest_ref: scalar\n---\n")
    (root / "record.MD").write_text(stringify_frontmatter({"manifest_ref": [identifier]}))
    result = CliRunner().invoke(cli, ["manifest", "verify", str(root)])
    assert result.exit_code == 1
    for fragment in (
        identifier,
        "record.MD",
        "manifest.jsonl:2",
        "manifest.jsonl:3",
        "nested/bad.md",
        "nested/manifest.jsonl",
    ):
        assert fragment in result.output
    assert CliRunner().invoke(cli, ["manifest", "merge", str(root)]).exit_code == 2
