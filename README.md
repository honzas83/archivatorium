# archivatorium

A specialized toolkit for cleaning, formatting, and validating OCR outputs processed by Large Language Models (LLMs).

## Features

- **Precision Tagging System**: A three-tiered tagging system (Conceptual, Entity, Topic) using flat production topic extraction for high accuracy and signal.

## Obsidian Export Structure

The `metadata` command generates Markdown files with a specific structure designed for Obsidian:

1. **YAML Frontmatter**: Contains core metadata such as `title`, `summary`, `pages`, `intent`, `date`, `archive_code`, and `source` (`[[pdf/<filename>.pdf]]`).
2. **Abstract Callout**: A block containing:
   - The document **title** and **abstract**.
   - **Mentioned Entities**: Hierarchical tags for mentioned states, organizations, cities, and people (e.g., `State/UK`, `Org/NATO`, `City/UK/London`, `Person/Andrae/K-W`).
   - **Categories/Topics**: Hierarchical tags extracted from a provided NATO taxonomy.
   - **Tags**: Flat, canonical conceptual keywords (e.g., `#NuclearStrategy`).

### LLM Providers

Metadata, tagging, and OCR support two explicit providers behind the same application interface:

- `ollama` is the default and preserves all existing commands, models, native options, prompts,
  retries, and output behavior.
- `e-infra` uses the OpenAI-compatible endpoint at `https://llm.ai.e-infra.cz/v1/`. Its default
  model is `qwen3.8-27b` for both metadata and OCR.

Both model-dependent commands accept `--llm-provider`, `--llm-base-url`, and
`--llm-api-key-file`. The existing `--host` option remains an endpoint alias. Supplying both endpoint
options with different values is an error. Archivatorium never switches providers after a failure.

For local processing, install and run [Ollama](https://ollama.com/):

```bash
ollama pull gemma4:31b
```

For e-INFRA, place the token in `E_INFRA_API_TOKEN` or select a protected file explicitly. The file
must be readable only by its owner:

```bash
chmod 600 /secure/path/e-infra-token
export E_INFRA_API_TOKEN="$(< /secure/path/e-infra-token)"
```

Never place a token directly in command arguments or commit credential files. The repository-local
`meta-api-key` name is ignored as a safety measure but is never discovered automatically.

## Usage

The four processing stages share the same syntax. Run `archivatorium COMMAND IN_DIR OUT_DIR` when installed, or `python archivatorium.py COMMAND IN_DIR OUT_DIR` from the checkout. Use separate input and output directories for each stage. Each stage leaves the source Markdown intact and carries PDFs into `pdf/` beside the corresponding output record. PDFs are hard-linked on compatible filesystems and copied across filesystems.

### 1. OCR Processing
Converts multipage PDF files in `INPUT_DIR` recursively to Markdown files in `OUTPUT_DIR` using the
selected vision model. Includes on-the-fly rendering and incremental per-page recovery/resumption.

```bash
archivatorium ocr [OPTIONS] INPUT_DIR OUTPUT_DIR
```

#### Options
- `--llm-provider [ollama|e-infra]`: Select one provider for the complete command (default: `ollama`).
- `--llm-base-url TEXT`: Provider endpoint; `--host` remains an alias.
- `--llm-api-key-file PATH`: Protected e-INFRA token file, taking precedence over `E_INFRA_API_TOKEN`.
- `--host TEXT`: URL for the Ollama server (or environment variable `OLLAMA_HOST`).
- `--user TEXT`: DigestAuth username (or environment variable `OLLAMA_USER`).
- `--password TEXT`: DigestAuth password (or environment variable `OLLAMA_PASSWORD`).
- `--model TEXT`: The VLM model name to use (default: `qwen3.5:9b`).
- `--mode [standard|qwen38|glm|firered]`: OCR request profile (default: `standard`). Standard mode preserves the existing prompts and previous-page context; Qwen 3.8 uses its dedicated Markdown transcription prompt; GLM uses the native `Text Recognition:` prompt, disables thinking, and recognizes every page independently; FireRed uses its Markdown-conversion prompt and recognizes every page without previous-page context.
- `--model-think [False|low|medium|high]`: Case-insensitive Qwen 3.8 reasoning effort (default: `medium`). `False` disables reasoning. Standard and FireRed continue to omit reasoning, and GLM continues to disable it regardless of this option.
- `--temperature FLOAT`: Override the selected mode's temperature (`>= 0`).
- `--top-p FLOAT`: Override top-p sampling (`0..1`).
- `--top-k INTEGER`: Override top-k sampling (`>= 0`).
- `--repeat-penalty FLOAT`: Override repetition penalty (`> 0`).
- `--repeat-last-n INTEGER`: Override how many recent tokens are checked for repetition (`-1` means the full context, `0` disables the check; GLM default: `512`).
- `--num-predict INTEGER`: Override maximum output tokens (`-1` or `>= 1`).
- `--dpi INTEGER`: DPI for page rendering (default: `300`).
- `--concurrency INTEGER`: Process up to 1 through 4 independent PDFs concurrently (default: `1`).
  Pages within one PDF remain sequential to preserve previous-page context and resume behavior.
- `--no-page-header`: Do not include `---\n\n# Page N\n\n` markers in the output (Note: this disables page-level resuming).

*Note: Requires system package `poppler` (e.g. `brew install poppler` on macOS or `apt-get install poppler-utils` on Linux).*

GLM mode requires an Ollama API server version 0.9.0 or newer. Mode selection and model selection are independent; select the actual remote model with `--model`:

```bash
archivatorium ocr \
  --host http://ollama.example:11434 \
  --mode glm \
  --model glm-ocr \
  INPUT_DIR OUTPUT_DIR
```

Without overrides, GLM mode sends `temperature=0.0`, `top_p=0.00001`, `top_k=1`, `repeat_penalty=1.1`, `repeat_last_n=512`, and `num_predict=8192`. The wider repetition window helps prevent runaway duplication of longer OCR passages. Explicit inference options replace only their corresponding mode defaults.

FireRed mode keeps the selected model and existing inference defaults, but sends its dedicated prompt without a system message or text from another page:

```bash
archivatorium ocr \
  --host http://ollama.example:11434 \
  --mode firered \
  --model firered-ocr \
  INPUT_DIR OUTPUT_DIR
```

For Qwen 3.8 OCR with reasoning disabled:

```bash
archivatorium ocr INPUT_DIR OUTPUT_DIR \
  --mode qwen38 \
  --model-think False
```

For e-INFRA Qwen 3.8 OCR:

```bash
archivatorium ocr INPUT_DIR OUTPUT_DIR \
  --llm-provider e-infra \
  --llm-api-key-file /secure/path/e-infra-token \
  --mode qwen38 \
  --model-think low \
  --concurrency 4
```

e-INFRA OCR streams visible output and validates that the selected model is available and
multimodal before sending an image. It supports `standard`, `qwen38`, and `firered` modes.
The `glm` mode, explicit `--top-k`, repetition options, and `--num-predict=-1` are rejected because
their Ollama-native semantics cannot be represented safely. Model availability can change; use
`--model` to select another service model and expect a clear error rather than automatic substitution.

e-INFRA metadata and tagging request up to 32,768 output tokens per call, including reasoning.
OCR and metadata use up to five attempts per model operation, including request errors and
metadata schema validation failures. If a metadata document still fails, the command makes up to
five document attempts in the same run, reusing completed extraction stages. If OCR fails,
the command saves completed pages to Markdown before moving on to the next PDF. Restarting
the same command resumes from the missing page using saved pages as context.
Keep page headers enabled (the default) for automatic resume; `--no-page-header` output cannot
identify completed pages.

### 2. Cleaning OCR Text
Removes headers/footers and reformats paragraphs.

```bash
archivatorium clean [OPTIONS] INPUT_DIR OUTPUT_DIR
```

#### Options
- `--mask TEXT`: Glob pattern for files to process (default: `*.md`).
- `--width INTEGER`: Typewriter width for wrapping (default: `80`).
- `--dry-run`: Identify boilerplate without writing primary output files.
- `--no-filtered`: Disable generation of `.filtered.md` sidecar files.
- `--frequency-file PATH`: Path for the consolidated frequency report within `OUTPUT_DIR` (default: `frequency.txt`).
- `--docx PATH`: Generate DOCX files alongside Markdown files.
- `--filter-file PATH`: Path to a text file containing phrases to filter out.

### 3. Extracting Metadata
Extracts structured data and flat production topics using the selected LLM provider.

```bash
archivatorium metadata INPUT_DIR OUTPUT_DIR --hierarchy-file topics/NATO_themes.yaml --tags-file topics/USEFUL_TAGS.yaml [OPTIONS]
```

Metadata extraction and tagging use up to 32,000 tokens of cleaned document text per request.
The effective allowance can be lower because the model also needs room for instructions, the
schema, taxonomy and tag guidance, and the response. Larger documents use an opening excerpt for
metadata and overlapping windows for tagging. If the opening excerpt yields no date, metadata also
checks an ending excerpt.

For exact counting, install the `model-tokenizer` extra and pass
`--llm-tokenizer-file /path/to/tokenizer.json` with the tokenizer for the deployed model.
Without that option, supported models use a conservative tokenizer bound. If capacity or a safe
token count cannot be verified, the command reports why the affected document could not be sized.
Use `archivatorium -v metadata ...` to see coverage and token diagnostics.

#### Options
- `--llm-provider [ollama|e-infra]`: Select one provider for the complete command (default: `ollama`).
- `--llm-base-url TEXT`: Provider endpoint; `--host` remains an alias.
- `--llm-api-key-file PATH`: Protected e-INFRA token file, taking precedence over `E_INFRA_API_TOKEN`.
- `--model TEXT`: Model override (defaults: Ollama `gemma4:31b`, e-INFRA `qwen3.8-27b`).
- `--model-think [False|low|medium|high]`: Case-insensitive reasoning effort for primary metadata extraction, conditional final-date extraction, and every tag-inference window (default: `medium`). `False` disables reasoning with a boolean request value.
- `--concurrency INTEGER`: Process up to 1 through 4 independent matching Markdown documents
  concurrently (default: `1`). Each document keeps its metadata and tagging calls sequential and
  starts from the same preflight vocabulary snapshot. Successful outputs are reconciled into the
  global tag, entity, and topic counters after processing.
- `--mask TEXT`: Glob pattern for Markdown files to enrich (default: `*.md`). Non-matching Markdown files are not sent to metadata or tagging enrichment.
- `--overwrite`: Overwrite existing files in output directory.
- `--hierarchy-file`: Required path to a YAML topic hierarchy (e.g., `topics/NATO_themes.yaml`).
- `--tags-file`: Required path to a YAML file containing useful tags (e.g., `topics/USEFUL_TAGS.yaml`).
- `--vault-root PATH` sets the Obsidian vault root. The default is `OUT_DIR`.
- `--pdf-dir PATH` supplies additional source PDFs. The command always looks for PDFs in `IN_DIR`.
- `--citekey-mode {stem,path}`: Deterministic citekey mode.
- `--dry-run`: Scan inputs and report planned metadata actions.

Example e-INFRA metadata and tagging run:

```bash
archivatorium metadata INPUT_DIR OUTPUT_DIR \
  --llm-provider e-infra \
  --llm-api-key-file /secure/path/e-infra-token \
  --model-think low \
  --concurrency 4 \
  --hierarchy-file topics/NATO_themes_v2.yaml \
  --tags-file topics/USEFUL_TAGS.yaml
```

Remote processing sends document content to e-INFRA. Use it only for material whose remote
processing is authorized. Provider identity, usage data, credentials, and private reasoning are not
written into archival output.

#### Selecting the NATO Topic Taxonomy

The original taxonomy remains available and unchanged. Select it explicitly for reproducible v1
processing:

```bash
archivatorium metadata INPUT_DIR OUTPUT_V1 \
  --hierarchy-file topics/NATO_themes.yaml \
  --tags-file topics/USEFUL_TAGS.yaml
```

The revised taxonomy is opt-in. Rerun metadata extraction from the source documents and write to a
separate output directory:

```bash
archivatorium metadata INPUT_DIR OUTPUT_V2 \
  --hierarchy-file topics/NATO_themes_v2.yaml \
  --tags-file topics/USEFUL_TAGS.yaml
```

V2 applies a universal substantive-subject rule: a topic must be an important subject of the
document, not merely a keyword, entity, meeting, citation, title, or passing reference. Weak matches
are omitted, and an empty thematic-topic list is valid.

Archivatorium does not migrate or rewrite v1 topic paths. The v2 hierarchy contains narrower and
split concepts, so adopting it requires reclassification through a fresh metadata run.

#### Controlled Conceptual Tags

`topics/USEFUL_TAGS.yaml` is a preferred seed vocabulary, not an allowlist. The model may introduce
a genuinely distinct concept when the document discusses it substantively. The prompt asks for the
principal concepts in descending importance, normally 5–12, but does not require weak tags to fill
that range.

The application then enforces document-level safety boundaries: at most 20 unique conceptual tags,
at most five tags novel to the current seed and established vocabulary, normalized exact
deduplication, and removal of tags that duplicate entity names. Entity separation also applies to
seed and established tags.

A valid new tag is written to its first source document immediately, but it is not offered as
preferred vocabulary to the following documents until it appears in two independent documents.
Existing archive output contributes to this count during the normal preflight scan; no vocabulary
database or migration is required. Existing documents are not rewritten automatically. Rerun
`metadata` with the desired taxonomy, tags file, reasoning effort, and output/overwrite policy to
adopt the revised selection behavior.

#### Person Entity Paths

New metadata runs store people surname-first as
`#Entities/Person/<surname>[/<given-name-or-initials>]`. For example, K-W Andrae and K. W. Andrae
both become `#Entities/Person/Andrae/K-W`, while Joseph M.A.H. Luns becomes
`#Entities/Person/Luns/Joseph-M-A-H`. If the given name is unknown, the surname-only form such as
`#Entities/Person/Andrae` is valid. Titles, ranks, and roles such as minister or secretary are not
included in the path.

Existing Person tags are not migrated automatically. Rerun `metadata` to generate the new
hierarchy, optionally selecting a reasoning effort:

```bash
archivatorium metadata INPUT_DIR OUTPUT_V2 \
  --hierarchy-file topics/NATO_themes_v2.yaml \
  --tags-file topics/USEFUL_TAGS.yaml \
  --model-think high
```

Generated PDFs are mirrored into a `pdf/` folder beside the generated Markdown file, and generated Markdown links to them as `[[pdf/<filename>.pdf]]`.

### 4. Interlinking Obsidian Vault
Cross-links records from the input vault using archive codes, then writes the linked records, indexes, and metadata exports to `OUT_DIR`.

```bash
archivatorium interlink [OPTIONS] IN_DIR OUT_DIR
```

#### Options
- `--dry-run`: Logs changes without writing.
- `--verbose`: Show detailed matching logs.
- `--force`: Regenerate all links, even if they already exist.
- `--unifications PATH`: Path to custom unification rules YAML.

## Processing provenance

For one manifest across stages and parallel jobs, set the shared directory to your release root before running the pipeline.

```bash
export ARCHIVATORIUM_MANIFEST_DIR="$PWD/release"
```

Run `ocr`, `clean`, `metadata`, and `interlink` as usual. Jobs can keep separate output directories and append to the same `release/manifest.jsonl` safely. Set the same absolute path in every job's environment, or pass `--manifest-dir DIRECTORY` to an individual command. All jobs need access to that directory on a filesystem that supports shared file locks and atomic rename.

Use `archivatorium ocr INPUT_DIR OUTPUT_DIR --dry-run` to preview candidate PDFs. Dry runs skip manifest and frontmatter writes. If OCR resumes with earlier pages intact, the record keeps the earlier OCR IDs and adds the new ID when it saves more recognized content.

Without a shared directory, each command carries the input's `manifest.jsonl` into its output root and adds its own entry. An existing output manifest keeps its entries, and any missing input entries are appended exactly once. The linked vault therefore includes the full history of the stages that fed it. The input manifest stays intact.

A generated record's YAML `manifest_ref` lists its contributing command IDs in order. Look them up to inspect the revision, effective settings, provider and model, and configuration checksums.

Ship the final `manifest.jsonl` with the release. Use `manifest merge` when assembling independent jobs that did not use a shared manifest. Run `manifest verify` to check a packaged release for missing references and ID conflicts.

```bash
archivatorium manifest merge FINAL_VAULT OCR_OUTPUT/manifest.jsonl CLEAN_OUTPUT/manifest.jsonl
archivatorium manifest verify FINAL_VAULT
```

## Development

Run quality checks:
```bash
ruff check .
mypy .
pytest
```
