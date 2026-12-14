# Research — Auditable Processing Provenance

## Invocation boundary and persistence

**Decision.** Create one command-scoped provenance context in each processing callback. Capture UTC start at callback entry. Use the existing stage output root (the vault for interlink). Share the context across OCR engines and metadata worker forks. Persist on demand before the first attributed write, and finalize once on normal exit, skips, controlled interruption, or a handled failure that produced no attributed record. Configuration or usage errors rejected before processing starts are outside the invocation boundary. Dry runs bypass the context entirely.

**Rationale.** Batch commands have several early-return and worker paths. A single context records the invocation even when all files are skipped, supports OCR's failure checkpoint, and gives model-backed commands time to observe the served ID and effective context settings. A process killed before the first persistence can leave no entry, with no attributed file published. Once recorded, the entry survives subsequent failures.

**Alternatives considered.** Per-file entries misrepresent batch scope. Reserving an incomplete entry and editing it later violates append-only history. Eager provider discovery would make otherwise successful empty or skipped jobs depend on a model server.

## Locks and safe publication

**Decision.** For a local stage manifest, hold an interprocess lock on a stable sibling lock file across reading, ID allocation, and publication. Use `secrets.token_hex(6)` and retry against IDs under that lock. Publish through a same-directory temporary file, synchronization, and atomic replacement while preserving the previous manifest bytes as a prefix. Synchronize directory metadata as part of publication and return success before any attributed Markdown is published. Serialize publish-once access among threads within a command as well.

**Rationale.** The collision check and write must be one transaction. Replacing an unchanging byte prefix plus one line preserves append-only history and avoids torn records after process termination. Locking a separate file keeps the lock stable across replacement. The number of manifest entries follows invocation count, so copying the log per invocation is acceptable for the targeted local workflow.

**Alternatives considered.** Unlocked appends race on ID allocation. In-place append plus a lock is faster but can leave a torn suffix if the process dies mid-write and would require recovery rules. A database would add a second history format and release dependency.

## Arguments, model identity, and settings

**Decision.** Record sanitized, explicitly supplied argument values under their canonical Click names. Store defaults and resolved values in stage-specific effective settings. Use allowlisted value capture rather than serializing CLI context or connection objects. Redact credential options, credential-file paths, and known secret values across captured fields. Retain the origin of a configured endpoint and redact URL userinfo, path, query, and fragment. Bind provider configuration to the values consumed by the stage and checksum the exact output-affecting file bytes used. Use the Git SHA when it describes the running package source, with an application-source fingerprint when the source differs from the commit or Git metadata is unavailable.

**Rationale.** `llm_factory.py` already resolves the provider, endpoint selection, credential source, and requested model. `ocr_engine.py` resolves the selected profile, reasoning, and overrides. The transport adapters add some provider defaults, and `llm_budget.py` lazily resolves and caches metadata context. Reuse these resolution paths so manifest values describe the actual run. Configuration inputs include clean's phrase filter, metadata's taxonomy, tags and optional tokenizer, effective vault template files when copied, and interlink's custom or default unifications file. Exclude credentials and credential-file digests.

**Decision.** Pass the model ID exposed by successful provider responses through the shared response facade and into the command context, including Ollama's structured wrapper and e-INFRA's complete and streaming paths. Record the requested model name separately. Use that model name as the identity fallback when the response carries no model field, and record the source of the identity. A command uses one served identity, and an incompatible later response is excluded before its content can be used. If a command has no usable model response, its entry still records the requested model and uses null for the served identity.

**Rationale.** `ModelResponse` currently retains response text and a provider request ID but drops the model field. The first usable identity can be captured without adding a provider call. Establishing one identity across worker threads prevents immutable entries from describing a different deployment than the one that contributed content. Normalize only equivalent provider spellings, such as Ollama's omitted default tag.

**Alternatives considered.** Persisting only the requested model can hide provider-side alias resolution. Adding mutable provider observations to the entry would change an existing command record.

## Carrying lineage across writers

**Decision.** Parse YAML frontmatter separately from Markdown body. In OCR, recognize legacy page delimiters before interpreting a leading block as YAML. Preserve prior IDs only when recognized pages from that checkpoint survive. Publish partial OCR through the existing exception path with a durably registered ID, and leave all-skipped checkpoints untouched. In metadata, read lineage from the selected input before reconciliation, serialize the field in YAML only, and use the existing atomic output path. Teach clean to wrap and filter only body text. Compare interlink's candidate document before adding provenance and use an atomic replace for changes, including bilingual links.

**Rationale.** The current header-enabled OCR algorithm retains all previously recognized nonblank pages or regenerates from scratch under its headerless mode. That policy can use a document-level ordered list without a per-page persisted format. The existing metadata overwrite path reads its selected source. Metadata can also mirror via hard links, so reserving manifest artifacts against mirroring and replacing updated records prevents accidental changes to upstream files. The current interlink language-versions row already uses the normal document rewrite path.

**Alternatives considered.** Per-page IDs require additional persisted state for a page-selection capability the current engine lacks. Destination-based metadata inheritance would incorrectly carry superseded IDs. Adding provenance to the text compared by interlink would turn a no-op into a change.

## Release assembly and verification

**Decision.** Add a Click `manifest` group with explicit merge-source manifests and standalone verification. The merge reads completed stage manifests and an existing release-root manifest if present, compares the full parsed entries, indexes references from packaged Markdown, then atomically publishes only on success. Use a release directory containing the intended Markdown and assets. Existing root entries remain in place and new distinct entries follow them. Verification reads only the root manifest and checks every packaged Markdown file, independently of interlink discovery.

**Rationale.** Explicit source paths allow manifests from independent jobs and stages. Semantic entry comparison accepts copied JSON with different whitespace or object-key order. An existing root can be the interlink stage manifest, so preserving it as the prefix allows assembly directly in a finished vault. Source path and line plus release-relative record paths make errors actionable. Existing tolerant frontmatter parsing must not let malformed provenance appear to be a legacy record.

**Alternatives considered.** Auto-discovering manifests under a release tree could import unrelated runs and would require staging copies inside the release. Silently selecting one conflicting entry would make record lineage ambiguous. Writing the release before verification would risk replacing a valid manifest with invalid data.
