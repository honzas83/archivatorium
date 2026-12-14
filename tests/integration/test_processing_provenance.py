import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

import pytest
from click.testing import CliRunner, Result

from archivatorium.cli import cli
from archivatorium.ocr_engine import OCREngine
from archivatorium.services.tagging_service import TaggingService
from archivatorium.utils.metadata import read_lineage
from tests.unit.test_ollama_client import create_mock_ollama_response

ENGLISH = "NPG-D(74)12_ENG"
FRENCH = "NPG-D(74)12_FRE"


def run(*args: str | Path) -> Result:
    result = CliRunner().invoke(cli, [str(arg) for arg in args])
    assert result.exit_code == 0, (result.output, result.exception)
    return result


def entries(root: Path) -> list[dict[str, Any]]:
    return [
        cast(dict[str, Any], json.loads(line))
        for line in (root / "manifest.jsonl").read_text().splitlines()
    ]


def fake_ocr(
    monkeypatch: pytest.MonkeyPatch,
    renderer: Callable[[OCREngine, Path, int], Path],
    pages: int = 1,
) -> None:
    monkeypatch.setattr(OCREngine, "count_pdf_pages", lambda *_: pages)
    monkeypatch.setattr(OCREngine, "render_pdf_page_to_png", renderer)


def model_reply(*args, **kwargs):
    if any("images" in message for message in kwargs["messages"]):
        path = Path(kwargs["messages"][-1]["images"][0])
        return {"model": "actual-ocr", "message": {"content": f"Recognized {path.stem}"}}
    text = kwargs["messages"][-1]["content"]
    language = "French" if "FRE" in text else "English"
    return create_mock_ollama_response(
        json.dumps(
            {
                "title": f"Archive Document {language}",
                "language": language,
                "archive_code": "NPG/D(74)12",
                "date": "1974-01-02",
                "manifest_ref": ["deadbeef1234"],
            }
        )
    )


def metadata_args(source: Path, vault: Path, hierarchy: Path, tags: Path) -> list[str | Path]:
    return ["metadata", source, vault, "--hierarchy-file", hierarchy, "--tags-file", tags]


@pytest.mark.parametrize("shared", [False, True])
def test_fresh_processing_and_clean_lineage(
    tmp_path, monkeypatch, hierarchy_file, useful_tags_file, shared
):
    pdf, ocr, cleaned, vault = [tmp_path / name for name in ("pdf", "ocr", "clean", "vault")]
    release = tmp_path / "release"
    if shared:
        monkeypatch.setenv("ARCHIVATORIUM_MANIFEST_DIR", str(release))
    pdf.mkdir()
    for name in (ENGLISH, FRENCH):
        (pdf / f"{name}.pdf").touch()
    fake_ocr(monkeypatch, lambda _engine, path, page: tmp_path / f"{path.stem}-{page}.png")
    with (
        patch("ollama.Client.chat", side_effect=model_reply),
        patch.object(TaggingService, "extract_tags"),
    ):
        run("ocr", pdf, ocr, "--password", "example-credential")
        run("clean", ocr, cleaned, "--width", "12")
        run(*metadata_args(cleaned if shared else ocr, vault, hierarchy_file, useful_tags_file))
        metadata_before = (vault / f"{ENGLISH}.md").read_bytes()
        run("interlink", vault, release)

    if shared:
        ocr_entry, clean, metadata, interlink = entries(release)
        assert not (ocr / "manifest.jsonl").exists()
        assert not (cleaned / "manifest.jsonl").exists()
        run("manifest", "verify", release)
    else:
        ocr_entry, clean = entries(cleaned)
        assert entries(ocr) == [ocr_entry]
        assert entries(vault) == entries(release)[:-1]
        _, metadata, interlink = entries(release)
        assert (
            (release / "manifest.jsonl")
            .read_bytes()
            .startswith((vault / "manifest.jsonl").read_bytes())
        )
        run("manifest", "verify", release)
    assert (vault / f"{ENGLISH}.md").read_bytes() == metadata_before
    source_pdf = pdf / f"{ENGLISH}.pdf"
    for stage in (ocr, cleaned, vault, release):
        assert (stage / "pdf" / source_pdf.name).samefile(source_pdf)
        assert not (stage / "pdf" / "pdf").exists()
    target = (release / f"{ENGLISH}.md").read_text()
    assert f"[French]({FRENCH}.md)" in target
    contributors = (
        [ocr_entry, clean, metadata, interlink] if shared else [ocr_entry, metadata, interlink]
    )
    assert read_lineage(target) == [row["command_id"] for row in contributors]
    assert ocr_entry["model"]["served_model_id"] == "actual-ocr"
    assert "example-credential" not in ((release if shared else ocr) / "manifest.jsonl").read_text()
    assert read_lineage((cleaned / f"{ENGLISH}.md").read_text()) == [
        ocr_entry["command_id"],
        clean["command_id"],
    ]
    assert "deadbeef1234" not in target


def test_interrupted_ocr_resume_and_metadata_regeneration(
    tmp_path, monkeypatch, hierarchy_file, useful_tags_file
):
    pdf, ocr, vault = [tmp_path / name for name in ("pdf", "ocr", "vault")]
    pdf.mkdir()
    for name in (ENGLISH, FRENCH):
        (pdf / f"{name}.pdf").touch()

    def render_interrupted(_engine, path, page):
        if page == 2:
            raise KeyboardInterrupt
        return tmp_path / f"{path.stem}-{page}-first.png"

    record = ocr / f"{ENGLISH}.md"
    release, repeat = tmp_path / "release", tmp_path / "repeat"
    final = release / record.name
    fake_ocr(monkeypatch, render_interrupted, pages=2)
    with (
        patch("ollama.Client.chat", side_effect=model_reply),
        patch.object(TaggingService, "extract_tags"),
    ):
        interrupted = CliRunner().invoke(cli, ["ocr", str(pdf), str(ocr)])
        assert interrupted.exit_code == 1
        first_id = entries(ocr)[0]["command_id"]
        assert read_lineage(record.read_text()) == [first_id]
        assert f"{ENGLISH}-1-first" in record.read_text()

        fake_ocr(
            monkeypatch,
            lambda _engine, path, page: tmp_path / f"{path.stem}-{page}-resume.png",
            pages=2,
        )
        run("ocr", pdf, ocr)
        second_id = entries(ocr)[1]["command_id"]
        assert f"{ENGLISH}-1-first" in record.read_text()
        assert f"{ENGLISH}-2-resume" in record.read_text()
        before_skip = record.read_bytes()
        run("ocr", pdf, ocr)
        assert record.read_bytes() == before_skip
        args = metadata_args(ocr, vault, hierarchy_file, useful_tags_file)
        run(*args)
        run("interlink", vault, release)
        before_noop = final.read_bytes()
        metadata_id = entries(vault)[-1]["command_id"]
        interlink_id = entries(release)[-1]["command_id"]
        assert read_lineage(final.read_text()) == [first_id, second_id, metadata_id, interlink_id]
        run("interlink", release, repeat)
        assert (repeat / final.name).read_bytes() == before_noop
        assert final.read_bytes() == before_noop
        assert entries(repeat)[:-1] == entries(release)
        assert entries(repeat)[-1]["command_id"] != interlink_id
        run("manifest", "verify", repeat)

        run("manifest", "verify", release)
        rows = {row["command_id"]: row["stage"] for row in entries(release)}
        assert [rows[ref] for ref in read_lineage(final.read_text())] == [
            "ocr",
            "ocr",
            "metadata",
            "interlink",
        ]

        run(*args, "--overwrite")
        assert read_lineage((vault / record.name).read_text()) == [
            first_id,
            second_id,
            entries(vault)[-1]["command_id"],
        ]
        assert final.read_bytes() == before_noop

        run("ocr", pdf, ocr, "--no-page-header")
        assert read_lineage(record.read_text()) == [entries(ocr)[-1]["command_id"]]


def test_legacy_and_dry_runs(tmp_path, monkeypatch, hierarchy_file, useful_tags_file):
    original, vault, preview = [tmp_path / name for name in ("legacy", "vault", "preview")]
    original.mkdir()
    legacy = original / f"{ENGLISH}.md"
    legacy.write_text("---\n\n# Page 1\n\nEnglish archive text\n")
    (original / f"{FRENCH}.md").write_text("---\n\n# Page 1\n\nFRE archive text\n")
    with (
        patch("ollama.Client.chat", side_effect=model_reply),
        patch.object(TaggingService, "extract_tags"),
    ):
        run(*metadata_args(original, vault, hierarchy_file, useful_tags_file))
        release = tmp_path / "release"
        run("interlink", vault, release)
    record = vault / legacy.name
    assert read_lineage((release / legacy.name).read_text()) == [
        entries(vault)[0]["command_id"],
        entries(release)[-1]["command_id"],
    ]
    assert read_lineage(legacy.read_text()) == []
    before = record.read_bytes(), (vault / "manifest.jsonl").read_bytes()
    monkeypatch.setattr(OCREngine, "count_pdf_pages", lambda *_: pytest.fail("unexpected PDF read"))
    (original / "sample.pdf").touch()
    commands = [
        ["ocr", original, preview],
        ["clean", original, preview, "--width", "12"],
        metadata_args(original, preview, hierarchy_file, useful_tags_file),
        ["interlink", vault, preview],
    ]
    for command in commands:
        run(*command, "--dry-run")
    assert not list(preview.rglob("*manifest*"))
    assert not list(preview.rglob("*.md"))
    run(
        *metadata_args(original, vault, hierarchy_file, useful_tags_file),
        "--dry-run",
        "--overwrite",
    )
    assert (record.read_bytes(), (vault / "manifest.jsonl").read_bytes()) == before


@pytest.mark.parametrize("shared", [False, True])
def test_release_from_parallel_processing_jobs(tmp_path, monkeypatch, shared):
    import shutil
    import subprocess
    import sys

    release = tmp_path / "release"
    release.mkdir()
    if shared:
        monkeypatch.setenv("ARCHIVATORIUM_MANIFEST_DIR", str(release))
    processes = []
    jobs = []
    for job in ("a", "b"):
        source, output = tmp_path / f"source-{job}", tmp_path / job
        source.mkdir()
        (source / f"{job}.md").write_text(f"Document {job} contains more than ten columns.\n")
        processes.append(
            subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "archivatorium.cli",
                    "clean",
                    str(source),
                    str(output),
                    "--width",
                    "10",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        )
        jobs.append(output)
    for process in processes:
        _, stderr = process.communicate(timeout=20)
        assert process.returncode == 0, stderr
    sources = []
    for job_path in jobs:
        sources.append(job_path / "manifest.jsonl")
        shutil.copy(next(job_path.glob("*.md")), release)
    if shared:
        assert not any(path.exists() for path in sources)
        assert {entry["outputs"]["root"] for entry in entries(release)} == {
            str(path) for path in jobs
        }
    else:
        duplicate = tmp_path / "copy.jsonl"
        shutil.copy(sources[0], duplicate)
        run("manifest", "merge", release, *sources, duplicate)
        duplicate.unlink()
    for directory in jobs:
        shutil.rmtree(directory)
    run("manifest", "verify", release)
    assert {row["command_id"] for row in entries(release)} == {
        read_lineage(path.read_text())[0] for path in release.glob("*.md")
    }


def test_resume_legacy_partial_without_inventing_a_reference(tmp_path, monkeypatch):
    pdf, ocr = tmp_path / "pdf", tmp_path / "ocr"
    pdf.mkdir()
    ocr.mkdir()
    (pdf / "doc.pdf").touch()
    target = ocr / "doc.md"
    target.write_text("---\n\n# Page 1\n\nkey: retained prior page\n")
    fake_ocr(monkeypatch, lambda _engine, path, page: tmp_path / f"{path.stem}-{page}.png", pages=2)
    with patch("ollama.Client.chat", side_effect=model_reply) as chat:
        run("ocr", pdf, ocr)
    assert chat.call_count == 1
    assert "key: retained prior page" in target.read_text()
    assert read_lineage(target.read_text()) == [entries(ocr)[0]["command_id"]]
