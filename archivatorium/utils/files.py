import errno
import filecmp
import os
import shutil
from collections.abc import Iterator
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from archivatorium.services.provenance import Invocation, atomic_publish, is_manifest_artifact

if TYPE_CHECKING:
    from archivatorium.processor import FrequencyStore


FREQUENCY_THRESHOLD = 5


def copy_file(source: Path, destination: Path) -> None:
    """Copy independently of existing output hard links."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as temp:
        copied = Path(temp) / destination.name
        shutil.copy2(source, copied)
        os.replace(copied, destination)


def pdf_record_path(relative_pdf: Path) -> Path:
    parent = relative_pdf.parent
    while parent.name.lower() == "pdf":
        parent = parent.parent
    return parent / relative_pdf.with_suffix(".md").name


def staged_pdf_path(relative_pdf: Path) -> Path:
    record = pdf_record_path(relative_pdf)
    return record.parent / "pdf" / record.with_suffix(".pdf").name


def pdf_sources(input_dir: Path) -> dict[Path, Path]:
    """Index source PDFs by their corresponding relative Markdown paths."""
    sources: dict[Path, Path] = {}
    for path in sorted(input_dir.rglob("*")):
        if path.suffix.lower() != ".pdf" or not path.is_file():
            continue
        record = pdf_record_path(path.relative_to(input_dir))
        if record in sources and not path.samefile(sources[record]):
            raise ValueError(f"Ambiguous source PDFs for {record}: {sources[record]} and {path}")
        sources[record] = path
    return sources


def stage_pdf(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(source.resolve(), target)
    except FileExistsError:
        if not source.samefile(target) and not filecmp.cmp(source, target, shallow=False):
            raise ValueError(f"Ambiguous mirrored PDF target already exists: {target}") from None
    except OSError as exc:
        if exc.errno not in {errno.EXDEV, errno.ENOTSUP, errno.EPERM, errno.EMLINK, errno.ENOSYS}:
            raise
        # Reserve by hard link or exclusive file creation so competing jobs cannot overwrite it.
        try:
            with source.open("rb") as original, target.open("xb") as copy:
                try:
                    shutil.copyfileobj(original, copy)
                except BaseException:
                    target.unlink()
                    raise
        except FileExistsError:
            if not filecmp.cmp(source, target, shallow=False):
                raise ValueError(
                    f"Ambiguous mirrored PDF target already exists: {target}"
                ) from None


def stage_pdfs(input_dir: Path, output_dir: Path) -> None:
    for source in pdf_sources(input_dir).values():
        stage_pdf(source, output_dir / staged_pdf_path(source.relative_to(input_dir)))


def stage_assets(input_dir: Path, output_dir: Path, *, skip: set[Path] | None = None) -> list[Path]:
    """Copy unchanged files, returning their output paths, and stage all PDFs."""
    stage_pdfs(input_dir, output_dir)
    copied = []
    for path in sorted(input_dir.rglob("*")):
        if (
            path.is_file()
            and path.suffix.lower() != ".pdf"
            and not is_manifest_artifact(path)
            and path.name != ".DS_Store"
            and (skip is None or path not in skip)
        ):
            target = output_dir / path.relative_to(input_dir)
            copy_file(path, target)
            copied.append(target)
    return copied


def initialize_vault_from_template(
    template_dir: Path, output_dir: Path, invocation: Invocation | None = None
) -> None:
    """
    Initializes an Obsidian vault in output_dir by copying all
    files from template_dir.
    """
    if not template_dir.exists():
        return

    output_dir.mkdir(parents=True, exist_ok=True)

    for item in template_dir.rglob("*"):
        if item.is_file():
            # Skip common OS junk
            if item.name == ".DS_Store" or is_manifest_artifact(item):
                continue

            rel_path = item.relative_to(template_dir)
            dst = output_dir / rel_path
            dst.parent.mkdir(parents=True, exist_ok=True)
            if invocation is None:
                copy_file(item, dst)
            else:
                data = item.read_bytes()
                invocation.configuration("vault_template", item, data)
                atomic_publish(dst, data)
                shutil.copystat(item, dst)


def scan_files(input_dir: Path, mask: str = "*.md") -> Iterator[Path]:
    """Recursively scan input_dir for files matching the mask, excluding sidecar .filtered.md files."""
    if not input_dir.exists():
        raise FileNotFoundError(f"Input directory not found: {input_dir}")

    for path in input_dir.rglob(mask):
        if (
            path.is_file()
            and path.suffix.lower() == ".md"
            and not path.name.endswith(".filtered.md")
            and not is_manifest_artifact(path)
        ):
            yield path


def get_output_path(input_file: Path, input_dir: Path, output_dir: Path) -> Path:
    """Calculate the mirrored output path for a given input file."""
    relative_path = input_file.relative_to(input_dir)
    return output_dir / relative_path


def ensure_directory_exists(path: Path) -> None:
    """Ensure the directory for the given path exists."""
    path.parent.mkdir(parents=True, exist_ok=True)


def get_filtered_path(output_path: Path) -> Path:
    """Calculate the sidecar .filtered.md path for a given output path."""
    return output_path.with_suffix(output_path.suffix + ".filtered.md")


def generate_frequency_report(report_path: Path, store: "FrequencyStore") -> None:
    """Write the consolidated frequency report to the specified path."""
    # Filter entries with total_count > FREQUENCY_THRESHOLD and sort by total_count descending
    entries = [
        entry for entry in store.patterns.values() if entry.total_count > FREQUENCY_THRESHOLD
    ]
    entries.sort(key=lambda x: x.total_count, reverse=True)

    lines = (
        f"{entry.total_count} ({entry.file_count}): {entry.most_frequent_verbatim}\n"
        for entry in entries
    )
    atomic_publish(report_path, "".join(lines).encode("utf-8"))
