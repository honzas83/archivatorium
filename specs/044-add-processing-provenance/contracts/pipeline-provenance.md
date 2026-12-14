# Processing CLI and Markdown contract

## Processing commands

| Command | Destination manifest | Contribution boundary |
| --- | --- | --- |
| `archivatorium ocr INPUT_DIR OUTPUT_DIR` | `OUTPUT_DIR/manifest.jsonl` | Recognized content saved to generated Markdown, including partial checkpoints. |
| `archivatorium clean INPUT_DIR OUTPUT_DIR` | `OUTPUT_DIR/manifest.jsonl` | Clean transforms retained input into the main Markdown output. |
| `archivatorium metadata INPUT_DIR OUTPUT_DIR --hierarchy-file FILE --tags-file FILE` | `OUTPUT_DIR/manifest.jsonl` | Metadata writes an enriched record from its selected source. |
| `archivatorium interlink IN_DIR OUT_DIR` | `OUT_DIR/manifest.jsonl` | Interlink changes a document, including a change to its language-version links. |

Use either `python archivatorium.py COMMAND IN_DIR OUT_DIR` from the checkout or the installed `archivatorium COMMAND IN_DIR OUT_DIR`. The input and output trees must be separate. Interlink writes linked records and indexes to `OUT_DIR`. To check a no-op, use an already linked vault as the next input. Each stage carries PDFs into `pdf/` beside the corresponding record, including PDFs already staged under `pdf/`. The stage hard-links these files when possible and copies when the filesystem cannot create a hard link. Unchanged Markdown in a staged output is an independent copy.

A non-dry processing invocation appends one entry, including when there are no eligible files or every eligible file is skipped. Help and usage errors before processing begins produce zero entries. A successful entry is available before its ID can appear in Markdown, and a publication failure stops attributed writes and causes a CLI error. Independent invocations with identical arguments get different IDs. One invocation with many workers shares one ID.

Each CLI entry records the UTC start time in `started_at` and the shell-quoted invocation in `command`. The latter preserves the order of the argument values received by Archivatorium and redacts sensitive values. Entries written by earlier versions remain readable.

All four commands accept `--manifest-dir DIRECTORY` or the `ARCHIVATORIUM_MANIFEST_DIR` environment variable to append directly to `DIRECTORY/manifest.jsonl`. An explicit option takes precedence. Document output locations follow the normal stage arguments. Parallel jobs that use the same release directory coordinate through its manifest lock and can ship that manifest directly.

Before writing stage outputs, the command carries forward any `IN_DIR/manifest.jsonl` entries to the selected manifest destination. It copies the input manifest when starting a new history and otherwise appends missing entries in input order. Existing entries stay intact. Identical entries are deduplicated and conflicting IDs stop the stage with an error. When both paths refer to the shared manifest, the stage appends its new invocation to that same log.

`--dry-run` writes neither manifest entries nor frontmatter. The new OCR preview discovers candidate PDFs without contacting a model or writing OCR output. Existing clean dry-run reporting can still write its existing frequency report and filtered-line sidecar under its current options.

Generic asset mirroring leaves manifest files, locks, and temporary artifacts to the provenance writer. Markdown copied unchanged carries its existing frontmatter verbatim. Clean's diagnostics and document indexes are ancillary outputs. The contribution contract covers the generated records.

## Effective settings

- **OCR** Records render DPI, page-header policy, selected mode and request profile, previous-page context policy, resolved reasoning and generation settings, and worker count. Use the provider-translated defaults where Archivatorium supplies them. A setting left to the provider is represented as provider-controlled.
- **Clean** Records the selected mask, effective width, filtering and ancillary output options, and the digest of the filter file used when applicable.
- **Metadata** Records the mask, citekey mode, overwrite policy, worker count, effective PDF and vault locations, reasoning and generation defaults, and the effective token-budget policy, including resolved context limits once used. Identifies the taxonomy, useful tags, optional tokenizer, and effective template files by digest.
- **Interlink** Records the input and output vault locations and force policy and identifies the custom or default unifications file by digest when used.

Model-backed settings identify the provider, requested model, and served identity according to the [data model](../data-model.md). Capture settings and file digests from the values actually applied. Avoid recording file contents, provider request or response bodies, endpoint secrets, and secret-derived checksums.

## Frontmatter

```yaml
---
manifest_ref: ["7c3e9a1f4d82", "a9b70c3d6e15", "d2f6408a9c31"]
---
```

Block-style YAML lists are equivalent. Always serialize each ID as a string, including digits-only IDs. Preserve contribution order instead of sorting by timestamp or ID. The pipeline emits the field separately from model metadata.

With default OCR page headers, the first heading follows frontmatter and later page headings have a horizontal rule before them. Resume also accepts earlier files with a rule before the first heading. Resume retains recognized pages and their known references. A newly saved page contribution adds the invocation ID. OCR with `--no-page-header` uses the existing no-resume regeneration behavior. Metadata regeneration with `--overwrite` derives lineage from the selected input even when the existing destination contains newer IDs. A no-op interlink or a skipped file preserves the existing record bytes. A legacy record can acquire its first ID when a stage contributes.
