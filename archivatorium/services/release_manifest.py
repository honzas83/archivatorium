"""Merge invocation manifests and verify document lineage in a release."""

import json
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from archivatorium.services.provenance import (
    MANIFEST_NAME,
    CommandEntry,
    append_entries,
    atomic_publish,
    manifest_lock,
    parse_entry,
)
from archivatorium.utils.metadata import read_lineage


@dataclass(frozen=True)
class Occurrence:
    entry: CommandEntry
    path: Path
    line: int
    is_root: bool

    def location(self) -> str:
        return f"{self.path}:{self.line}"


@dataclass(frozen=True)
class ReleaseCheck:
    entries: int
    references: int
    findings: list[str]


def _collect(
    path: Path,
    raw: bytes,
    occurrences: dict[str, list[Occurrence]],
    findings: list[str],
    *,
    is_root: bool = False,
) -> None:
    for number, line in enumerate(raw.splitlines(), 1):
        try:
            entry = parse_entry(line)
        except ValueError:
            findings.append(f"{path}:{number}: invalid command entry")
        else:
            occurrences[entry.command_id].append(Occurrence(entry, path, number, is_root))


def _release_files(root: Path, findings: list[str]) -> Iterator[Path]:
    def unreadable(error: OSError) -> None:
        directory = Path(error.filename).relative_to(root) if error.filename else Path(".")
        findings.append(f"{directory}: cannot scan release directory")

    for directory, subdirectories, files in root.walk(on_error=unreadable):
        subdirectories.sort()
        yield from (directory / name for name in sorted(files))


def _scan_release(root: Path, findings: list[str]) -> dict[str, list[str]]:
    references: dict[str, list[str]] = defaultdict(list)
    for path in _release_files(root, findings):
        relative = path.relative_to(root).as_posix()
        if path.name == MANIFEST_NAME and path.parent != root:
            findings.append(f"{relative}: extra release manifest")
        if path.suffix.lower() != ".md" or not path.is_file():
            continue
        try:
            ids = read_lineage(path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeError):
            findings.append(f"{relative}: cannot read Markdown")
        except ValueError:
            findings.append(f"{relative}: invalid manifest_ref frontmatter")
        else:
            for identifier in ids:
                references[identifier].append(relative)
    return references


def _check(
    occurrences: dict[str, list[Occurrence]], references: dict[str, list[str]], findings: list[str]
) -> list[CommandEntry]:
    additions = []
    for identifier, copies in occurrences.items():
        content = {
            json.dumps(copy.entry.model_dump(mode="json"), sort_keys=True) for copy in copies
        }
        root_count = sum(copy.is_root for copy in copies)
        if len(content) != 1 or root_count > 1:
            problem = "conflicting entries" if len(content) != 1 else "duplicate release entries"
            locations = ", ".join(copy.location() for copy in copies)
            affected = ", ".join(references.get(identifier, ())) or "(unreferenced)"
            findings.append(f"{identifier}: {problem}: {locations}; records: {affected}")
        elif root_count == 0:
            additions.append(copies[0].entry)

    for identifier, records in references.items():
        if identifier not in occurrences:
            findings.append(f"{identifier}: missing command entry; records: {', '.join(records)}")
    return additions


def _inspect(root: Path, sources: tuple[Path, ...]) -> ReleaseCheck:
    root_manifest = root / MANIFEST_NAME
    findings: list[str] = []
    occurrences: dict[str, list[Occurrence]] = defaultdict(list)
    try:
        original = root_manifest.read_bytes()
    except FileNotFoundError:
        original = b""
        if not sources:
            findings.append(f"{root_manifest}: missing release manifest")
    except OSError:
        original = b""
        findings.append(f"{root_manifest}: cannot read release manifest")
    _collect(root_manifest, original, occurrences, findings, is_root=True)
    for path in sources:
        if path.resolve() == root_manifest.resolve() and root_manifest.exists():
            continue
        try:
            raw = path.read_bytes()
        except OSError:
            findings.append(f"{path}: cannot read source manifest")
        else:
            _collect(path, raw, occurrences, findings)
    references = _scan_release(root, findings)
    additions = _check(occurrences, references, findings)
    if sources and not findings and (additions or not root_manifest.exists()):
        atomic_publish(root_manifest, append_entries(original, additions))
    return ReleaseCheck(len(occurrences), sum(map(len, references.values())), findings)


def inspect_release(root: Path, sources: tuple[Path, ...] = ()) -> ReleaseCheck:
    if sources:
        with manifest_lock(root / MANIFEST_NAME):
            return _inspect(root, sources)
    return _inspect(root, ())
