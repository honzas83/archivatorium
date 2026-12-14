import logging
import os
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from functools import wraps
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any, cast

import click

from archivatorium.core import run_processing
from archivatorium.data_model import ProcessingConfig
from archivatorium.processor_metadata import MetadataProcessor
from archivatorium.services.indexing_service import IndexEntry, IndexingService
from archivatorium.services.interlinking_service import InterlinkingService
from archivatorium.services.llm_budget import DOCUMENT_TOKEN_LIMIT, SizingError
from archivatorium.services.llm_client import LLMClient, LLMError
from archivatorium.services.llm_factory import (
    LLMCommand,
    ModelConnection,
    ProviderName,
    ProviderSelection,
    build_llm_client,
    build_metadata_budget,
    resolve_connection,
    validate_ocr_configuration,
)
from archivatorium.services.ollama_client import OllamaClient
from archivatorium.services.provenance import (
    Invocation,
    ProvenanceError,
    Stage,
    is_manifest_artifact,
)
from archivatorium.services.release_manifest import inspect_release
from archivatorium.services.tagging_service import TaggingService
from archivatorium.services.windowing_service import SlidingWindowService
from archivatorium.utils.files import (
    copy_file,
    initialize_vault_from_template,
    pdf_sources,
    stage_assets,
    stage_pdf,
    stage_pdfs,
    staged_pdf_path,
)
from archivatorium.utils.logging import setup_logging
from archivatorium.utils.model_think import (
    MODEL_THINK_CHOICE,
    MODEL_THINK_DEFAULT,
    ModelThink,
    convert_model_think,
)

logger = logging.getLogger("archivatorium.cli")


@dataclass(frozen=True)
class _Launcher:
    tokens: tuple[str, ...]


class _AuditGroup(click.Group):
    def parse_args(self, ctx: click.Context, args: list[str]) -> list[str]:
        launcher = ctx.obj
        prefix = (
            launcher.tokens
            if isinstance(launcher, _Launcher)
            else (ctx.info_name or "archivatorium",)
        )
        ctx.meta["command_tokens"] = (*prefix, *args)
        return super().parse_args(ctx, args)


def _audit_command(stage: Stage) -> Callable[[Callable[..., None]], Callable[..., None]]:
    def decorate(callback: Callable[..., None]) -> Callable[..., None]:
        @wraps(callback)
        def run(**parameters: Any) -> None:
            manifest_dir = parameters.pop("manifest_dir", None)
            input_dir = parameters["input_dir"]
            root = parameters["output_dir"]
            _require_distinct_trees(input_dir, root)
            if parameters.get("dry_run"):
                callback(**parameters, invocation=None)
                return
            context = click.get_current_context()
            supplied = {
                name: value
                for name, value in parameters.items()
                if context.get_parameter_source(name) == click.core.ParameterSource.COMMANDLINE
            }
            if (
                context.get_parameter_source("manifest_dir")
                == click.core.ParameterSource.COMMANDLINE
            ):
                supplied["manifest_dir"] = manifest_dir
            invocation = Invocation(
                stage,
                root,
                supplied,
                manifest_dir=manifest_dir,
                command_tokens=context.meta.get("command_tokens", ()),
                value_options={
                    spelling: option.nargs
                    for option in context.command.get_params(context)
                    if isinstance(option, click.Option) and not option.is_flag and not option.count
                    for spelling in option.opts
                },
            )
            invocation.inputs["root"] = input_dir
            invocation.settings.update(
                {
                    key: value
                    for key, value in parameters.items()
                    if key
                    not in {
                        "input_dir",
                        "output_dir",
                        "vault_dir",
                        "dry_run",
                        "user",
                        "password",
                        "llm_api_key_file",
                        "host",
                        "llm_base_url",
                    }
                }
            )
            if manifest_dir is not None:
                invocation.settings["manifest_dir"] = manifest_dir.absolute()
            try:
                try:
                    callback(**parameters, invocation=invocation)
                finally:
                    if invocation.active:
                        invocation.persist()
            except ProvenanceError as exc:
                raise click.ClickException(str(exc)) from None

        return click.option(
            "--manifest-dir",
            type=click.Path(file_okay=False, path_type=Path),
            envvar="ARCHIVATORIUM_MANIFEST_DIR",
            help="Append to manifest.jsonl in this shared directory.",
            show_envvar=True,
        )(run)

    return decorate


def _require_distinct_trees(input_dir: Path, output_dir: Path) -> None:
    source, target = input_dir.resolve(), output_dir.resolve()
    if source.is_relative_to(target) or target.is_relative_to(source):
        raise click.UsageError("IN_DIR and OUT_DIR must be separate, non-overlapping directories")
    for path in output_dir.rglob("*"):
        if path.is_symlink():
            linked = path.resolve()
            if linked.is_relative_to(source) or source.is_relative_to(linked):
                raise click.UsageError(f"Output contains a symlink overlapping IN_DIR: {path}")


def _record_model(invocation: Invocation, connection: ModelConnection) -> None:
    invocation.model = {
        "provider": connection.provider,
        "requested_model_id": connection.model,
        "served_model_id": None,
        "identity_source": None,
    }
    endpoint = connection.endpoint
    if connection.provider == "ollama" and endpoint is None:
        endpoint = os.environ.get("OLLAMA_HOST") or "http://localhost:11434"
    invocation.settings.update(model=connection.model, endpoint=endpoint)
    if connection.secret:
        invocation.secrets += (connection.secret,)


def _validate_num_predict(
    _ctx: click.Context, _param: click.Parameter, value: int | None
) -> int | None:
    if value is not None and value != -1 and value < 1:
        raise click.BadParameter("must be -1 or greater than or equal to 1")
    return value


def _log_ocr_overall_timing(started_at: float, attempted_pages: int) -> None:
    total_seconds = perf_counter() - started_at
    if attempted_pages:
        logger.info(
            "OCR overall timing: overall_attempted_pages=%d overall_total_seconds=%.3f "
            "overall_average_seconds_per_page=%.3f",
            attempted_pages,
            total_seconds,
            total_seconds / attempted_pages,
        )
    else:
        logger.info(
            "OCR overall timing: overall_attempted_pages=%d overall_total_seconds=%.3f "
            "overall_average_seconds_per_page=unavailable",
            attempted_pages,
            total_seconds,
        )


def _log_ocr_cumulative_timing(started_at: float, attempted_pages: int) -> None:
    """Report current batch throughput measured from OCR command entry."""
    elapsed_seconds = perf_counter() - started_at
    if attempted_pages:
        logger.info(
            "OCR cumulative timing: attempted_pages_since_command_start=%d "
            "elapsed_seconds_since_command_start=%.3f "
            "average_seconds_per_page_since_command_start=%.3f",
            attempted_pages,
            elapsed_seconds,
            elapsed_seconds / attempted_pages,
        )
    else:
        logger.info(
            "OCR cumulative timing: attempted_pages_since_command_start=%d "
            "elapsed_seconds_since_command_start=%.3f "
            "average_seconds_per_page_since_command_start=unavailable",
            attempted_pages,
            elapsed_seconds,
        )


@click.group(cls=_AuditGroup)
@click.option("-v", "--verbose", is_flag=True, help="Increase output verbosity.")
def cli(verbose: bool) -> None:
    """A toolkit for cleaning, formatting, and validating OCR outputs processed by LLMs."""
    setup_logging(verbose=verbose)


@cli.command()
@click.argument(
    "input_dir", metavar="IN_DIR", type=click.Path(exists=True, file_okay=False, path_type=Path)
)
@click.argument("output_dir", metavar="OUT_DIR", type=click.Path(file_okay=False, path_type=Path))
@click.option("--mask", default="*.md", help="Glob pattern for files to process (default: *.md).")
@click.option(
    "--width",
    default=80,
    type=int,
    help="Typewriter width. Lines longer than this are wrapped (default: 80).",
)
@click.option(
    "--dry-run", is_flag=True, help="Identify boilerplate without writing primary output files."
)
@click.option(
    "--no-filtered",
    "save_filtered",
    is_flag=True,
    default=True,
    help="Disable generation of .filtered.md sidecar files.",
)
@click.option(
    "--frequency-file",
    type=click.Path(path_type=Path),
    default=Path("frequency.txt"),
    help="Path for the consolidated frequency report (within output_dir).",
)
@click.option(
    "--docx",
    type=click.Path(path_type=Path),
    help="Path to generate DOCX files alongside MD.",
)
@click.option(
    "--filter-file",
    type=click.Path(path_type=Path),
    help="Path to a text file containing phrases to filter out.",
)
@_audit_command("clean")
def clean(  # noqa: PLR0913
    input_dir: Path,
    output_dir: Path,
    mask: str,
    width: int,
    dry_run: bool,
    save_filtered: bool,
    frequency_file: Path,
    docx: Path | None,
    filter_file: Path | None,
    invocation: Invocation | None = None,
) -> None:
    """Post-process OCR Markdown files (wrapping, filtering boilerplate)."""
    config = ProcessingConfig(
        input_dir=input_dir,
        output_dir=output_dir,
        input_mask=mask,
        typewriter_width=width,
        dry_run=dry_run,
        save_filtered=save_filtered,
        frequency_file_path=frequency_file,
        docx_output_dir=docx,
        filter_file_path=filter_file,
    )
    report = output_dir / frequency_file if frequency_file.parent == Path(".") else frequency_file
    if report.resolve().is_relative_to(input_dir.resolve()):
        raise click.UsageError("The frequency report cannot be written inside IN_DIR")
    if docx is not None and not dry_run:
        _require_distinct_trees(input_dir, docx)
    if is_manifest_artifact(report.resolve()):
        raise click.UsageError("The frequency report cannot use a reserved manifest filename")
    if invocation is not None:
        invocation.begin(input_dir)
        if filter_file is not None:
            invocation.inputs["filter"] = filter_file
        invocation.outputs["frequency_report"] = report
        if docx is not None:
            invocation.outputs["docx"] = docx
    try:
        run_processing(config, invocation)
    except (OSError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc


@cli.command()
@click.argument(
    "input_dir", metavar="IN_DIR", type=click.Path(exists=True, file_okay=False, path_type=Path)
)
@click.argument("output_dir", metavar="OUT_DIR", type=click.Path(file_okay=False, path_type=Path))
@click.option("--mask", default="*.md", help="Glob pattern for files to process (default: *.md).")
@click.option(
    "--llm-provider",
    type=click.Choice(["ollama", "e-infra"]),
    default="ollama",
    show_default=True,
    help="LLM service to use.",
)
@click.option("--llm-base-url", help="Provider endpoint URL; --host remains an alias.")
@click.option(
    "--llm-api-key-file",
    type=click.Path(path_type=Path),
    help="Protected file containing the e-INFRA API token.",
)
@click.option(
    "--llm-tokenizer-file",
    type=click.Path(exists=True, dir_okay=False, readable=True, path_type=Path),
    help="Local tokenizer.json matching the selected model (model-tokenizer extra).",
)
@click.option(
    "--model", default=None, help="Model to use (provider-specific default when omitted)."
)
@click.option(
    "--model-think",
    type=MODEL_THINK_CHOICE,
    callback=convert_model_think,
    default=MODEL_THINK_DEFAULT,
    show_default=True,
    help="Reasoning effort for metadata extraction and tag inference.",
)
@click.option(
    "--pdf-dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    help="Additional directory containing source PDFs.",
)
@click.option("--vault-root", type=click.Path(path_type=Path), help="Root of the Obsidian vault.")
@click.option(
    "--hierarchy-file",
    type=click.Path(exists=True, path_type=Path),
    required=True,
    help="Path to themes/taxonomy YAML.",
)
@click.option(
    "--tags-file",
    type=click.Path(exists=True, path_type=Path),
    required=True,
    help="Path to useful tags YAML.",
)
@click.option(
    "--citekey-mode",
    type=click.Choice(["stem", "path"]),
    default="stem",
    show_default=True,
    help="Deterministic citekey generation mode.",
)
@click.option("--overwrite", is_flag=True, help="Overwrite existing output files.")
@click.option("--dry-run", is_flag=True, help="If set, logs metadata without writing files.")
@click.option(
    "--concurrency",
    type=click.IntRange(min=1, max=4),
    default=1,
    show_default=True,
    help="Maximum Markdown metadata jobs processed in parallel.",
)
@click.option("--host", help="Ollama server URL.")
@_audit_command("metadata")
def metadata(  # noqa: PLR0913
    input_dir: Path,
    output_dir: Path,
    mask: str,
    llm_provider: ProviderName,
    llm_base_url: str | None,
    llm_api_key_file: Path | None,
    llm_tokenizer_file: Path | None,
    model: str | None,
    model_think: ModelThink,
    pdf_dir: Path | None,
    vault_root: Path | None,
    hierarchy_file: Path,
    tags_file: Path,
    citekey_mode: str,
    overwrite: bool,
    dry_run: bool,
    concurrency: int,
    host: str | None = None,
    invocation: Invocation | None = None,
) -> None:
    """Extract metadata using the selected LLM and generate archival Markdown."""
    try:
        connection = resolve_connection(
            ProviderSelection(
                provider=llm_provider,
                command=LLMCommand.METADATA,
                endpoint_input=llm_base_url,
                legacy_host=host,
                model_input=model,
                credential_file=llm_api_key_file,
            )
        )
        llm_client = build_llm_client(connection, ollama_client_factory=OllamaClient)
        budget_policy = build_metadata_budget(
            llm_client, connection.model, llm_tokenizer_file, invocation
        )
    except (LLMError, SizingError) as exc:
        raise click.UsageError(str(exc)) from exc

    resolved_model = connection.model
    effective_vault_root = vault_root or output_dir
    effective_pdf_dir = pdf_dir or input_dir
    if invocation is not None:
        _record_model(invocation, connection)
        cast(LLMClient | OllamaClient, llm_client).response_observer = invocation.observe_model
        invocation.inputs.update(pdf=effective_pdf_dir, taxonomy=hierarchy_file, tags=tags_file)
        invocation.outputs["vault"] = effective_vault_root
        invocation.settings.update(
            temperature=0,
            document_token_limit=DOCUMENT_TOKEN_LIMIT if budget_policy is not None else None,
            token_counter="local" if llm_tokenizer_file else "conservative",
        )

    template_dir = Path("obsidian_template")
    windowing_service = SlidingWindowService(load_encoding=budget_policy is None)
    tagging_service = TaggingService(
        ollama_client=llm_client,
        windowing_service=windowing_service,
        themes_path=hierarchy_file,
        useful_tags_path=tags_file,
        model_name=resolved_model,
        model_think=model_think,
        budget_policy=budget_policy,
        invocation=invocation,
    )

    if invocation is not None:
        invocation.begin(input_dir)
    if template_dir.exists() and not dry_run:
        initialize_vault_from_template(template_dir, output_dir, invocation)

    processor = MetadataProcessor(
        ollama_client=llm_client,
        output_dir=output_dir,
        overwrite=overwrite,
        vault_root=effective_vault_root,
        pdf_dir=effective_pdf_dir,
        tagging_service=tagging_service,
        input_dir=input_dir,
        citekey_mode=citekey_mode,
        model_think=model_think,
        budget_policy=budget_policy,
        invocation=invocation,
    )
    processor.preflight_scan()

    matching_markdown = set(processor.get_files(input_dir, mask=mask, all_files=False))
    files = sorted(processor.get_files(input_dir, mask=mask, all_files=True))
    if not dry_run:
        try:
            stage_pdfs(input_dir, output_dir)
            if effective_pdf_dir.resolve() != input_dir.resolve():
                stage_pdfs(effective_pdf_dir, output_dir)
        except (OSError, ValueError) as exc:
            raise click.ClickException(str(exc)) from exc

    if not files:
        click.echo("No files found to process.")
        return

    def process_non_metadata_file(input_file: Path) -> None:
        if input_file.suffix.lower() != ".pdf":
            copy_file(input_file, output_dir / input_file.relative_to(input_dir))

    if concurrency == 1 or dry_run:
        with click.progressbar(files, label="Processing files") as bar:
            for input_file in bar:
                relative_path = input_file.relative_to(input_dir)
                output_file = output_dir / relative_path

                try:
                    is_md = input_file.suffix.lower() == ".md"
                    is_filtered = input_file.name.endswith(".filtered.md")

                    if dry_run:
                        click.echo(f"\n[DRY-RUN] Would consider {relative_path}")
                        continue

                    if is_md and not is_filtered and input_file in matching_markdown:
                        # Get 50 most frequent tags
                        frequent_tags = [
                            tag for tag, _ in processor.conceptual_tag_counts.most_common(50)
                        ]
                        processor.process_file(input_file, output_file, frequent_tags)
                    else:
                        process_non_metadata_file(input_file)
                except Exception as e:
                    click.echo(f"\nError processing {relative_path}: {e}", err=True)
        return

    metadata_files = [
        input_file
        for input_file in files
        if input_file.suffix.lower() == ".md"
        and not input_file.name.endswith(".filtered.md")
        and input_file in matching_markdown
    ]
    metadata_file_set = set(metadata_files)
    frequent_tags = [tag for tag, _ in processor.conceptual_tag_counts.most_common(50)]

    with click.progressbar(length=len(files), label="Processing files") as parallel_bar:
        for input_file in files:
            if input_file in metadata_file_set:
                continue
            relative_path = input_file.relative_to(input_dir)
            try:
                process_non_metadata_file(input_file)
            except Exception as e:
                click.echo(f"\nError processing {relative_path}: {e}", err=True)
            parallel_bar.update(1)

        def process_metadata_file(input_file: Path) -> tuple[Path, bool]:
            worker = processor.fork_for_parallel_document()
            relative_path = input_file.relative_to(input_dir)
            succeeded = worker.process_file(
                input_file,
                output_dir / relative_path,
                frequent_tags,
            )
            return relative_path, succeeded

        with ThreadPoolExecutor(max_workers=concurrency) as executor:
            futures = {
                executor.submit(process_metadata_file, input_file): input_file
                for input_file in metadata_files
            }
            for future in as_completed(futures):
                input_file = futures[future]
                relative_path = input_file.relative_to(input_dir)
                try:
                    completed_path, succeeded = future.result()
                    if succeeded:
                        processor.ingest_parallel_output(output_dir / completed_path)
                except Exception as exc:
                    click.echo(f"\nError processing {relative_path}: {exc}", err=True)
                parallel_bar.update(1)


@cli.command()
@click.argument(
    "input_dir", metavar="IN_DIR", type=click.Path(exists=True, file_okay=False, path_type=Path)
)
@click.argument("output_dir", metavar="OUT_DIR", type=click.Path(file_okay=False, path_type=Path))
@click.option("--mask", default="*.md", help="Glob pattern for files to process (default: *.md).")
@click.option("--template-dir", type=click.Path(exists=True, path_type=Path), required=True)
def obsidian(input_dir: Path, output_dir: Path, mask: str, template_dir: Path) -> None:
    """Generate an Obsidian vault from processed Markdown and metadata."""
    initialize_vault_from_template(template_dir, output_dir)
    # Mirroring logic has been integrated into the metadata pass directly.
    # Leaving command as placeholder or for pure template init.


@cli.command()
@click.argument(
    "input_dir", metavar="IN_DIR", type=click.Path(exists=True, file_okay=False, path_type=Path)
)
@click.argument("output_dir", metavar="OUT_DIR", type=click.Path(file_okay=False, path_type=Path))
@click.option("--dry-run", is_flag=True, help="If set, logs changes without writing to files.")
@click.option("--verbose", is_flag=True, help="Show detailed matching logs.")
@click.option("--force", is_flag=True, help="Regenerate all links, even if they already exist.")
@click.option(
    "--unifications",
    type=click.Path(exists=True, path_type=Path),
    help="Path to custom unification rules YAML.",
)
@_audit_command("interlink")
def interlink(
    input_dir: Path,
    output_dir: Path,
    dry_run: bool,
    verbose: bool,
    force: bool,
    unifications: Path | None,
    invocation: Invocation | None = None,
) -> None:
    """Stage a linked vault and generate indices and metadata exports in OUT_DIR."""

    if invocation is not None:
        invocation.begin(input_dir)
    copied = None
    if not dry_run:
        try:
            copied = stage_assets(input_dir, output_dir)
        except (OSError, ValueError) as exc:
            raise click.ClickException(str(exc)) from exc
    service = InterlinkingService(
        input_dir if dry_run else output_dir, unifications_path=unifications, invocation=invocation
    )

    click.echo(f"Scanning vault: {service.vault_dir}")
    service.discover(copied)

    click.echo(f"Interlinking {len(service.code_map)} unique archive codes...")
    service.interlink_all(dry_run=dry_run, verbose=verbose, force=force)

    click.echo("Generating Markdown indices and XLSX export...")
    # Map final (potentially updated) VaultDocuments to IndexEntries
    indexer = IndexingService(output_dir)
    for doc in service.documents:
        entry = IndexEntry(
            doc_path=Path(doc.vault_relative_path),
            title=doc.frontmatter.get("title", doc.path.stem),
            summary=doc.frontmatter.get("summary", ""),
            date=doc.frontmatter.get("date", ""),
            raw_metadata=doc.frontmatter,
            canonical_tags=doc.canonical_tags,
        )
        indexer.entries.append(entry)

    if not dry_run:
        output_dir.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=output_dir) as temp:
            workbook = Path(temp) / "metadata_index.xlsx"
            indexer.generate_xlsx(workbook)
            workbook.replace(output_dir / workbook.name)
        indexer.generate_markdown_indices()
    else:
        click.echo("[DRY-RUN] Would generate index files and metadata_index.xlsx")

    click.echo("Done.")


@cli.command()
@click.argument(
    "input_dir", metavar="IN_DIR", type=click.Path(exists=True, file_okay=False, path_type=Path)
)
@click.argument("output_dir", metavar="OUT_DIR", type=click.Path(file_okay=False, path_type=Path))
@click.option(
    "--llm-provider",
    type=click.Choice(["ollama", "e-infra"]),
    default="ollama",
    show_default=True,
    help="LLM service to use.",
)
@click.option("--llm-base-url", help="Provider endpoint URL; --host remains an alias.")
@click.option(
    "--llm-api-key-file",
    type=click.Path(path_type=Path),
    help="Protected file containing the e-INFRA API token.",
)
@click.option("--host", help="Ollama server URL.")
@click.option("--user", help="DigestAuth username.")
@click.option("--password", help="DigestAuth password.")
@click.option(
    "--model",
    default=None,
    show_default="qwen3.5:9b for Ollama; qwen3.8-27b for e-INFRA",
    help="VLM model to use.",
)
@click.option(
    "--mode",
    type=click.Choice(["standard", "qwen38", "glm", "firered"]),
    default="standard",
    show_default=True,
    help="OCR request profile to use.",
)
@click.option(
    "--temperature",
    type=click.FloatRange(min=0.0),
    help="Override the selected mode's temperature.",
)
@click.option(
    "--top-p",
    type=click.FloatRange(min=0.0, max=1.0),
    help="Override the selected mode's top-p sampling value.",
)
@click.option(
    "--top-k",
    type=click.IntRange(min=0),
    help="Override the selected mode's top-k sampling value.",
)
@click.option(
    "--repeat-penalty",
    type=click.FloatRange(min=0.0, min_open=True),
    help="Override the selected mode's repetition penalty.",
)
@click.option(
    "--repeat-last-n",
    type=click.IntRange(min=-1),
    help="Override how many recent tokens are checked for repetition (-1 means num_ctx).",
)
@click.option(
    "--num-predict",
    type=int,
    callback=_validate_num_predict,
    help="Override maximum output tokens (-1 means unlimited).",
)
@click.option(
    "--model-think",
    type=MODEL_THINK_CHOICE,
    callback=convert_model_think,
    default=MODEL_THINK_DEFAULT,
    show_default=True,
    help="Reasoning effort for Qwen 3.8 OCR.",
)
@click.option("--dpi", type=int, default=300, show_default=True, help="DPI for page rendering.")
@click.option(
    "--concurrency",
    type=click.IntRange(min=1, max=4),
    default=1,
    show_default=True,
    help="Maximum PDF OCR jobs processed in parallel.",
)
@click.option(
    "--no-page-header",
    is_flag=True,
    help="Do not include Page headers in the output.",
)
@click.option(
    "--dry-run", is_flag=True, help="List candidate PDFs without model calls or output writes."
)
@_audit_command("ocr")
def ocr(  # noqa: PLR0913
    input_dir: Path,
    output_dir: Path,
    llm_provider: ProviderName,
    llm_base_url: str | None,
    llm_api_key_file: Path | None,
    host: str | None,
    user: str | None,
    password: str | None,
    model: str | None,
    mode: str,
    temperature: float | None,
    top_p: float | None,
    top_k: int | None,
    repeat_penalty: float | None,
    repeat_last_n: int | None,
    num_predict: int | None,
    model_think: ModelThink,
    dpi: int,
    concurrency: int,
    no_page_header: bool,
    dry_run: bool = False,
    invocation: Invocation | None = None,
) -> None:
    """OCR multipage PDF files using the selected vision model."""
    if dry_run:
        try:
            for path in pdf_sources(input_dir).values():
                click.echo(f"[DRY-RUN] Would OCR {path.relative_to(input_dir)}")
        except (OSError, ValueError) as exc:
            raise click.ClickException(str(exc)) from exc
        return

    started_at = perf_counter()
    overall_attempted_pages = 0
    try:
        from archivatorium.ocr_engine import (
            OCR_CONTEXT_TOKENS,
            InferenceOverrides,
            OCREngine,
            resolve_ocr_mode,
        )

        try:
            connection = resolve_connection(
                ProviderSelection(
                    provider=llm_provider,
                    command=LLMCommand.OCR,
                    endpoint_input=llm_base_url,
                    legacy_host=host,
                    model_input=model,
                    credential_file=llm_api_key_file,
                )
            )
            validate_ocr_configuration(
                connection,
                mode=mode,
                user=user,
                password=password,
                temperature=temperature,
                top_p=top_p,
                top_k=top_k,
                repeat_penalty=repeat_penalty,
                repeat_last_n=repeat_last_n,
                num_predict=num_predict,
            )
            llm_client = (
                cast(LLMClient, build_llm_client(connection))
                if connection.provider == "e-infra"
                else None
            )
        except LLMError as exc:
            raise click.UsageError(str(exc)) from exc

        if invocation is not None:
            _record_model(invocation, connection)
            if connection.provider == "ollama":
                invocation.secrets += (
                    user or os.environ.get("OLLAMA_USER", ""),
                    password or os.environ.get("OLLAMA_PASSWORD", ""),
                )
            profile = resolve_ocr_mode(mode)
            effective = (
                profile.default_options()
                | InferenceOverrides(
                    temperature, top_p, top_k, repeat_penalty, repeat_last_n, num_predict
                ).explicit_options()
            )
            if connection.provider == "e-infra":
                from archivatorium.services.einfra_client import EINFRA_OCR_OUTPUT_TOKENS

                effective = {
                    "max_completion_tokens": effective.get("num_predict")
                    or EINFRA_OCR_OUTPUT_TOKENS,
                    **{key: effective[key] for key in ("temperature", "top_p") if key in effective},
                }
            else:
                effective["num_ctx"] = OCR_CONTEXT_TOKENS
            invocation.settings.update(
                generation_options=effective,
                previous_page_context=profile.include_previous_page_context,
                model_think=model_think if mode == "qwen38" else profile.think,
                page_header=not no_page_header,
            )
            invocation.begin(input_dir)

        def build_ocr_engine() -> OCREngine:
            return OCREngine(
                host=connection.endpoint,
                user=user,
                password=password,
                model=connection.model,
                dpi=dpi,
                mode=mode,
                temperature=temperature,
                top_p=top_p,
                top_k=top_k,
                repeat_penalty=repeat_penalty,
                repeat_last_n=repeat_last_n,
                num_predict=num_predict,
                model_think=model_think,
                llm_client=llm_client,
                invocation=invocation,
            )

        engine = build_ocr_engine() if concurrency == 1 else None

        # Recursively find pdf files
        try:
            pdf_files = pdf_sources(input_dir)
            for pdf_file in pdf_files.values():
                stage_pdf(pdf_file, output_dir / staged_pdf_path(pdf_file.relative_to(input_dir)))
        except (OSError, ValueError) as exc:
            raise click.ClickException(str(exc)) from exc

        if not pdf_files:
            click.echo(f"No PDF files found in {input_dir}")
            return

        click.echo(f"Found {len(pdf_files)} PDF files to process.")
        if concurrency == 1:
            assert engine is not None
            with click.progressbar(pdf_files, label="Processing PDFs") as bar:
                for rel_path in bar:
                    pdf_file = pdf_files[rel_path]
                    output_md = output_dir / rel_path
                    try:
                        engine.run_ocr(
                            input_pdf=pdf_file,
                            output_md=output_md,
                            page_header=not no_page_header,
                        )
                    except Exception as e:
                        click.echo(
                            f"\nError processing {pdf_file.relative_to(input_dir)}: {e}", err=True
                        )
                    finally:
                        overall_attempted_pages += engine.last_run_attempted_pages
                        _log_ocr_cumulative_timing(started_at, overall_attempted_pages)
            return

        def process_pdf(rel_path: Path) -> tuple[Path, int, Exception | None]:
            engine = build_ocr_engine()
            pdf_file = pdf_files[rel_path]
            output_md = output_dir / rel_path
            error: Exception | None = None
            try:
                engine.run_ocr(
                    input_pdf=pdf_file,
                    output_md=output_md,
                    page_header=not no_page_header,
                )
            except Exception as exc:
                error = exc
            return rel_path, engine.last_run_attempted_pages, error

        with (
            ThreadPoolExecutor(max_workers=concurrency) as executor,
            click.progressbar(length=len(pdf_files), label="Processing PDFs") as parallel_bar,
        ):
            futures = {executor.submit(process_pdf, pdf_file): pdf_file for pdf_file in pdf_files}
            for future in as_completed(futures):
                rel_path = futures[future]
                attempted_pages = 0
                error: Exception | None = None
                try:
                    rel_path, attempted_pages, error = future.result()
                except Exception as exc:
                    error = exc
                if error is not None:
                    source_path = pdf_files[rel_path].relative_to(input_dir)
                    click.echo(f"\nError processing {source_path}: {error}", err=True)
                overall_attempted_pages += attempted_pages
                _log_ocr_cumulative_timing(started_at, overall_attempted_pages)
                parallel_bar.update(1)
    finally:
        _log_ocr_overall_timing(started_at, overall_attempted_pages)


@cli.group()
def manifest() -> None:
    """Collect and verify release provenance."""


@manifest.command("merge")
@click.argument("release_root", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.argument(
    "source_manifest", nargs=-1, required=True, type=click.Path(dir_okay=False, path_type=Path)
)
def merge_manifest(release_root: Path, source_manifest: tuple[Path, ...]) -> None:
    """Merge completed SOURCE_MANIFEST files into RELEASE_ROOT."""
    _release_manifest_result(release_root, source_manifest)


@manifest.command("verify")
@click.argument("release_root", type=click.Path(exists=True, file_okay=False, path_type=Path))
def verify_manifest(release_root: Path) -> None:
    """Verify all Markdown references against the release-root manifest."""
    _release_manifest_result(release_root)


def _release_manifest_result(root: Path, sources: tuple[Path, ...] = ()) -> None:
    try:
        result = inspect_release(root, sources)
    except OSError:
        raise click.ClickException(f"Cannot access release manifest in {root}") from None
    if result.findings:
        for finding in result.findings:
            click.echo(finding, err=True)
        raise click.exceptions.Exit(1)
    click.echo(f"Verified {result.entries} command entries and {result.references} references.")


def main() -> None:
    """Main entry point for the CLI."""
    launcher: tuple[str, ...] = (sys.argv[0],)
    original_prefix = sys.orig_argv[: len(sys.orig_argv) - len(sys.argv) + 1]
    if original_prefix[-2:] == ["-m", "archivatorium.cli"]:
        launcher = (sys.executable, *original_prefix[1:])
    elif sys.argv[0] == "archivatorium.py":
        launcher = ("./archivatorium.py",)
    cli(obj=_Launcher(launcher))


if __name__ == "__main__":
    main()
