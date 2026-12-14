"""Command-level provenance and durable JSON Lines publication."""

import fcntl
import hashlib
import json
import os
import re
import shlex
import subprocess
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from secrets import token_hex
from tempfile import NamedTemporaryFile
from threading import Lock
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator

MANIFEST_NAME = "manifest.jsonl"
PRIVATE_PREFIX = ".manifest.jsonl."
ID_PATTERN = r"[0-9a-f]{12}"
CommandID = Annotated[str, StringConstraints(pattern=f"^{ID_PATTERN}$")]
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Stage = Literal["ocr", "clean", "metadata", "interlink"]


class ProvenanceError(RuntimeError):
    """Report a provenance failure without exposing raw entry data."""


class Revision(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    kind: Literal["git", "sha256"]
    value: str

    @field_validator("value")
    @classmethod
    def validate_hash(cls, value: str) -> str:
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", value):
            raise ValueError("invalid revision hash")
        return value


class ConfigurationFile(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    role: str
    path: str
    sha256: Digest


class ModelIdentity(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    provider: Literal["ollama", "e-infra"]
    requested_model_id: str
    served_model_id: str | None
    identity_source: Literal["response", "request"] | None


class CommandEntry(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    schema_version: Literal[1]
    command_id: CommandID
    stage: Stage
    started_at: str
    arguments: dict[str, Any]
    command: str | None = None
    software_revision: Revision
    inputs: dict[str, str]
    outputs: dict[str, str]
    settings: dict[str, Any]
    model: ModelIdentity | None
    config_files: list[ConfigurationFile]

    @field_validator("schema_version", mode="before")
    @classmethod
    def validate_version(cls, value: object) -> object:
        if type(value) is not int:
            raise ValueError("expected an integer schema version")
        return value

    @field_validator("started_at")
    @classmethod
    def validate_utc(cls, value: str) -> str:
        if datetime.fromisoformat(value).utcoffset() != timedelta(0):
            raise ValueError("expected a UTC timestamp")
        return value


def _json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON field")
    return result


def _invalid_constant(_: str) -> None:
    raise ValueError("invalid JSON number")


def parse_entry(raw: bytes) -> CommandEntry:
    return CommandEntry.model_validate(
        json.loads(
            raw.decode("utf-8"), object_pairs_hook=_json_object, parse_constant=_invalid_constant
        )
    )


def parse_manifest(raw: bytes, location: str) -> list[CommandEntry]:
    entries = []
    for line, content in enumerate(raw.splitlines(), 1):
        try:
            entries.append(parse_entry(content))
        except ValueError:
            raise ProvenanceError(f"{location}:{line}: invalid command entry") from None
    return entries


def entry_content(entry: CommandEntry) -> str:
    """Compare entries independently of JSON formatting and object key order."""
    return json.dumps(entry.model_dump(mode="json", exclude_unset=True), sort_keys=True)


def _unique_entries(raw: bytes, path: Path) -> dict[str, CommandEntry]:
    entries: dict[str, CommandEntry] = {}
    positions: dict[str, int] = {}
    for line, entry in enumerate(parse_manifest(raw, str(path)), 1):
        identifier = entry.command_id
        if identifier in positions:
            raise ProvenanceError(
                f"Duplicate command ID {identifier} at {path}:{positions[identifier]} and {path}:{line}"
            )
        entries[identifier] = entry
        positions[identifier] = line
    return entries


def is_manifest_artifact(path: Path) -> bool:
    return path.name == MANIFEST_NAME or path.name.startswith(PRIVATE_PREFIX)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def software_revision() -> Revision:
    package = Path(__file__).resolve().parents[1]
    root = package.parent
    if (root / ".git").exists():
        try:
            status = subprocess.check_output(
                ["git", "status", "--porcelain", "--", package.name], cwd=root
            )
            if not status:
                head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root)
                return Revision(kind="git", value=head.decode("ascii").strip())
        except (OSError, subprocess.SubprocessError):
            pass
    fingerprint = hashlib.sha256()
    for path in sorted(package.rglob("*.py")):
        fingerprint.update(path.relative_to(package).as_posix().encode() + b"\0")
        fingerprint.update(hashlib.sha256(path.read_bytes()).digest())
    return Revision(kind="sha256", value=fingerprint.hexdigest())


@contextmanager
def manifest_lock(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_name(PRIVATE_PREFIX + "lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def atomic_publish(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        prefix = PRIVATE_PREFIX if path.name == MANIFEST_NAME else f".{path.name}."
        with NamedTemporaryFile(dir=path.parent, prefix=prefix, delete=False) as handle:
            temporary = Path(handle.name)
            if path.exists():
                temporary.chmod(path.stat().st_mode & 0o777)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def read_existing(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return b""


def append_entries(original: bytes, entries: list[CommandEntry]) -> bytes:
    separator = b"\n" if original and not original.endswith(b"\n") else b""
    return (
        original
        + separator
        + b"".join(
            entry.model_dump_json(exclude_unset=True).encode("utf-8") + b"\n" for entry in entries
        )
    )


def carry_manifest(source: Path, destination: Path) -> None:
    if source.resolve() == destination.resolve():
        return
    try:
        incoming = read_existing(source)
        if not incoming:
            return
        inherited = _unique_entries(incoming, source)
        with manifest_lock(destination):
            original = read_existing(destination)
            existing = _unique_entries(original, destination)
            additions = []
            for identifier, entry in inherited.items():
                previous = existing.get(identifier)
                if previous is None:
                    additions.append(entry)
                elif entry_content(previous) != entry_content(entry):
                    raise ProvenanceError(
                        f"Conflicting command ID {identifier} in {source} and {destination}"
                    )
            if additions:
                updated = append_entries(original, additions) if original else incoming
                atomic_publish(destination, updated)
    except OSError as exc:
        raise ProvenanceError(f"Could not carry manifest from {source} to {destination}") from exc


def safe_endpoint(value: str) -> str:
    try:
        parts = urlsplit(value if "://" in value else f"//{value}")
        if parts.hostname:
            host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
            port = f":{parts.port}" if parts.port is not None else ""
            scheme = f"{parts.scheme}://" if parts.scheme else ""
            return f"{scheme}{host}{port}"
    except ValueError:
        pass
    return "[redacted]"


def sanitize(value: Any, secrets: tuple[str, ...], key: str = "") -> Any:
    if key in {"password", "user", "llm_api_key_file"}:
        return "[redacted]"
    if isinstance(value, Path):
        value = str(value)
    if isinstance(value, str):
        if key in {"host", "llm_base_url", "endpoint"}:
            value = safe_endpoint(value)
        for secret in secrets:
            if secret and (len(secret) >= 4 or secret == value):
                value = value.replace(secret, "[redacted]")
        return value
    if isinstance(value, dict):
        return {name: sanitize(item, secrets, name) for name, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [sanitize(item, secrets) for item in value]
    return value


def shell_command(
    tokens: tuple[str, ...], secrets: tuple[str, ...], value_options: Mapping[str, int]
) -> str:
    """Redact argument values before quoting the executed argument vector."""
    sensitive_options = {"--user", "--password", "--llm-api-key-file", "--host", "--llm-base-url"}
    safe_tokens = []
    arguments = iter(tokens)
    for token in arguments:
        if token == "--":
            safe_tokens.append(token)
            safe_tokens.extend(sanitize(argument, secrets) for argument in arguments)
            break
        option, equals, value = token.partition("=")
        key = option[2:].replace("-", "_") if option in sensitive_options else ""
        argument_count = value_options.get(option, int(bool(key)))
        if equals:
            safe_tokens.append(
                f"{option}={sanitize(value, secrets, key)}"
                if argument_count
                else sanitize(token, secrets)
            )
        else:
            safe_tokens.append(option if argument_count else sanitize(token, secrets))
        for _ in range(argument_count - int(bool(equals))):
            safe_tokens.append(sanitize(next(arguments, ""), secrets, key))
    return shlex.join(safe_tokens)


class Invocation:
    def __init__(
        self,
        stage: Stage,
        root: Path,
        arguments: dict[str, Any],
        *,
        manifest_dir: Path | None = None,
        command_tokens: tuple[str, ...] = (),
        value_options: Mapping[str, int] | None = None,
    ) -> None:
        self.stage = stage
        self.path = (manifest_dir if manifest_dir is not None else root) / MANIFEST_NAME
        self.arguments = arguments
        self.command_tokens = command_tokens
        self.value_options = {} if value_options is None else value_options
        self.started_at = datetime.now(UTC).isoformat()
        self.inputs: dict[str, Path | str] = {}
        self.outputs: dict[str, Path | str] = {"root": root}
        self.settings: dict[str, Any] = {}
        self.model: dict[str, Any] | None = None
        self.secrets: tuple[str, ...] = ()
        self.config_files: list[ConfigurationFile] = []
        self.active = False
        self._lock = Lock()
        self._id: str | None = None
        self._error: ProvenanceError | None = None

    def begin(self, input_dir: Path) -> None:
        carry_manifest(input_dir / MANIFEST_NAME, self.path)
        self.active = True

    def configuration(self, role: str, path: Path, data: bytes) -> None:
        self.config_files.append(
            ConfigurationFile(role=role, path=str(path.absolute()), sha256=digest(data))
        )

    def observe_model(self, returned: str | None) -> None:
        with self._lock:
            if self.model is None:
                return
            previous = self.model["served_model_id"]
            if not returned and previous is not None:
                return
            model = returned or self.model["requested_model_id"]
            if returned and self._id is None and self.model["identity_source"] == "request":
                previous = None
            if previous is not None and not self._same_model(previous, model):
                raise ProvenanceError("Provider returned incompatible model identities")
            if previous is None:
                self.model["served_model_id"] = model
                self.model["identity_source"] = "response" if returned else "request"

    def _same_model(self, left: str, right: str) -> bool:
        if self.model is not None and self.model["provider"] == "ollama":
            left = left if ":" in left.rsplit("/", 1)[-1] else f"{left}:latest"
            right = right if ":" in right.rsplit("/", 1)[-1] else f"{right}:latest"
        return left == right

    def persist(self) -> str:
        with self._lock:
            if self._error is not None:
                raise self._error
            if self._id is not None:
                return self._id
            try:
                self._id = self._publish()
            except (OSError, ValueError, ProvenanceError) as exc:
                self._error = ProvenanceError(f"Could not persist invocation in {self.path}")
                raise self._error from exc
            return self._id

    def _publish(self) -> str:
        with manifest_lock(self.path):
            original = read_existing(self.path)
            ids = _unique_entries(original, self.path)
            while (new_id := token_hex(6)) in ids:
                pass
            entry = CommandEntry(
                schema_version=1,
                command_id=new_id,
                stage=self.stage,
                started_at=self.started_at,
                arguments=sanitize(self.arguments, self.secrets),
                software_revision=software_revision(),
                inputs=self._locations(self.inputs),
                outputs=self._locations(self.outputs),
                settings=sanitize(self.settings, self.secrets),
                model=(
                    ModelIdentity.model_validate(
                        {
                            **self.model,
                            "requested_model_id": sanitize(
                                self.model["requested_model_id"], self.secrets
                            ),
                            "served_model_id": sanitize(
                                self.model["served_model_id"], self.secrets
                            ),
                        }
                    )
                    if self.model is not None
                    else None
                ),
                config_files=[
                    item.model_copy(update={"path": sanitize(item.path, self.secrets)})
                    for item in self.config_files
                ],
            )
            if self.command_tokens:
                entry.command = shell_command(self.command_tokens, self.secrets, self.value_options)
            atomic_publish(self.path, append_entries(original, [entry]))
            return new_id

    def _locations(self, paths: dict[str, Path | str]) -> dict[str, str]:
        return {
            key: sanitize(str(path.absolute() if isinstance(path, Path) else path), self.secrets)
            for key, path in paths.items()
        }
