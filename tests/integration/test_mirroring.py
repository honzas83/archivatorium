import os

from archivatorium.utils.metadata import mirror_file


def test_mirror_file_hardlink(tmp_path):
    source_dir = tmp_path / "source"
    target_dir = tmp_path / "target"
    source_dir.mkdir()

    source_file = source_dir / "test.pdf"
    source_file.write_bytes(b"PDF CONTENT")

    target_file = target_dir / "test.pdf"

    mirror_file(source_file, target_file)

    assert target_file.exists()
    assert target_file.read_bytes() == b"PDF CONTENT"

    # Check if it's a hardlink (same inode)
    # Note: This might fail on some filesystems (like shared drives in Docker),
    # but on local Mac/Linux it should work.
    source_stat = os.stat(source_file)
    target_stat = os.stat(target_file)

    assert source_stat.st_ino == target_stat.st_ino


def test_mirror_file_fallback_on_exists(tmp_path):
    source_file = tmp_path / "source.txt"
    source_file.write_text("New Content")

    target_file = tmp_path / "target.txt"
    target_file.write_text("Old Content")

    # mirror_file should overwrite with copy if link fails or target exists
    mirror_file(source_file, target_file)

    assert target_file.read_text() == "New Content"


def test_stage_pdf_copies_on_exdev_without_overwriting_other_content(tmp_path, monkeypatch):
    import errno

    import pytest

    from archivatorium.utils.files import stage_pdf

    original = tmp_path / "source.pdf"
    original.write_bytes(b"original")
    target = tmp_path / "staged" / "pdf" / original.name

    def cross_device(*args):
        raise OSError(errno.EXDEV, "simulated different devices")

    monkeypatch.setattr(os, "link", cross_device)
    stage_pdf(original, target)
    stage_pdf(original, target)
    assert target.read_bytes() == original.read_bytes()
    assert not target.samefile(original)
    target.write_bytes(b"another document")
    with pytest.raises(ValueError, match="Ambiguous mirrored PDF"):
        stage_pdf(original, target)
    assert original.read_bytes() == b"original"
    assert target.read_bytes() == b"another document"
