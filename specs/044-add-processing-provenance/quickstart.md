# Validation Quickstart — Auditable Processing Provenance

Run commands from the repository root with Python 3.12 and the project environment. The deterministic suite uses stub providers and generated PDF/Markdown fixtures. A live provider is optional for the manual smoke run. Keep manual inputs and outputs under `data/044-add-processing-provenance/`.

## Automated acceptance

Run the planned acceptance tests after implementation.

```bash
uv run pytest tests/integration/test_processing_provenance.py \
  tests/contract/test_pipeline_provenance.py \
  tests/contract/test_release_manifest.py \
  tests/unit/test_provenance.py
```

| Acceptance flow | Expected evidence |
| --- | --- |
| Fresh OCR → metadata → interlink | Three IDs resolve from the packaged record in that order. Include a same-code English/French pair and verify the link and the interlink ID on the affected record. |
| Interrupted OCR and resume | Interrupt during a real OCR invocation after the first page completes. Confirm the partial checkpoint resolves the first OCR ID. Resume with page headers, preserve the first page, then run metadata and interlink. Resolve all four IDs from the final release, in order. |
| Metadata regeneration | Rerun using the original OCR output and `--overwrite`. The output contains the original OCR lineage and replacement metadata ID. |
| Repeated interlink | The second run records its own invocation. The target record bytes and reference list match the first run's output. |
| Legacy Markdown | The input has no reference field. After metadata and a link-changing interlink, the final record resolves both known IDs. |
| Read-only pipeline inputs | Run each stage with distinct input and output directories. Input Markdown bytes stay the same. Staged PDFs share the source inode on the same filesystem and use a single `pdf/` level. |
| Release from parallel jobs | Merge at least two job directories and a copied entry. Every ID resolves once. Inject a missing reference and a conflicting ID and check all affected record paths, both conflict locations, nonzero status, and preservation of the previously valid manifest. |

Also exercise clean with and without a content change, model-supplied provenance, dry runs for all four stages, zero-output invocations, exact configuration digests and redaction, same-destination ID collision retry, concurrent writers, and manifest write failure before document publication. For the OCR checkpoint case, inject an interruption on page two through the existing OCR test fixtures, then restart through the CLI against the saved partial output.

Run the existing stage regressions and quality gates after the new tests pass.

```bash
uv run pytest tests/integration/test_ocr_cli.py tests/integration/test_ocr_concurrency.py \
  tests/integration/test_metadata_command.py tests/integration/test_resume_safety.py \
  tests/integration/test_interlink_cli.py tests/integration/test_dry_run.py \
  tests/unit/test_ocr_engine.py
uv run ruff check .
uv run ruff format --check .
uv run flake8
uv run mypy .
uv run coverage run -m pytest -o addopts=''
uv run coverage report
```

## Manual release smoke run

Prepare a fresh directory as below. Put a synthetic same-code English/French PDF pair under `pdf`. Include its archive code and language in each document so the metadata records qualify for the interlink fixture behavior. With the normal provider configured, run the three stages against separate output roots. The default metadata taxonomy and tag inputs are those used in the project README.

```bash
work=data/044-add-processing-provenance
mkdir -p "$work/pdf"
export ARCHIVATORIUM_MANIFEST_DIR="$PWD/$work/vault"
uv run archivatorium ocr "$work/pdf" "$work/ocr"
uv run archivatorium metadata "$work/ocr" "$work/metadata" \
  --hierarchy-file topics/NATO_themes.yaml --tags-file topics/USEFUL_TAGS.yaml
uv run archivatorium interlink "$work/metadata" "$work/vault"
uv run archivatorium manifest verify "$work/vault"
```

All three stages append directly to the vault manifest. Inspect a linked document's `manifest_ref` against that manifest and confirm that the three entries describe OCR, metadata, and interlink in that order. For repeated-link validation, use the linked vault as input to a second interlink run with a separate output and compare the two record copies. For regeneration validation, target a separate vault copy and run metadata against the original `"$work/ocr"` input with `--overwrite`, then compare the references before interlinking again.

See the [processing contract](contracts/pipeline-provenance.md) for command behavior and the [release contract](contracts/release-manifest-cli.md) for parallel-job collection and diagnostics.
