# Metadata CLI Contract

## Invocation

Existing `archivatorium metadata INPUT_DIR OUTPUT_DIR` syntax, required hierarchy and tags files, provider/model selection, reasoning, concurrency, dry-run, and resume semantics continue to apply. Metadata and tagging share the same 32,000-token source cap.

| Planned option | Value | Behavior |
|---|---|---|
| `--llm-tokenizer-file` | Optional path to a local `tokenizer.json` matching the selected deployment | Uses the file for source and prompt token accounting without downloading a tokenizer. Requires the optional `model-tokenizer` extra. Report an actionable configuration error for unreadable files, invalid tokenizer configuration, or missing optional support when this option is supplied. |

Without the option, use a verified counting policy where one is available. If model capacity or safe counting cannot be determined, diagnostics identify which prerequisite is missing. This option does not change model selection or the 32,000 source-token cap.

## Coverage by pass

| Pass | Source sent |
|---|---|
| Primary metadata | Full cleaned document if it fits, otherwise the longest fitting opening range at a valid source boundary. |
| Date recovery | Independently sized ending range when primary metadata omitted source text and returned no official date. |
| Tagging | One request for a fit-sized document. Otherwise overlapping requests cover the full cleaned text, with the current tag validation and aggregation rules. |

Each request accounts for actual instructions, schema, filename, applicable guidance, framing, and the completion allowance. A 32,000-token document can fit only when the deployed context can accommodate these additional costs. Lower-context deployments may use smaller excerpts or windows. A tagging window that cannot advance ends that document with a clear sizing diagnostic.

## Diagnostics and outputs

- Identify full-text, excerpt, or windowed processing and give the reason whenever capacity or conservative counting reduces coverage. Report pass and limits at the appropriate log level. Counts can be inspected with the existing verbose mode.
- Keep source text, schema validation input values, raw provider errors, and credentials out of sizing diagnostics.
- Capacity errors use the existing document-failure reporting. A failed date-only pass preserves successful primary metadata. Existing output formats, output paths, and resume behavior still apply.
- Dry runs, no eligible files, and documents skipped through resume make no capacity-discovery request.
