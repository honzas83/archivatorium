# Feature Specification — Auditable Processing Provenance

**Feature Branch** `codex/044-add-processing-provenance`

**Created** 2026-12-14

**Status** Draft

**Input** Add auditable processing provenance to generated Archivatorium Markdown and ship a verifiable release manifest.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Trace a generated record (Priority: P1)

A researcher can open a generated Markdown record, follow its ordered references, and recover the exact invocations that contributed to that version.

**Why this priority.** The researcher needs the actual run information to understand how the record was produced.

**Independent Test.** Process a new record through OCR, metadata, and interlinking. Open the final Markdown and look up its references in the manifests.

**Acceptance Scenarios**

1. **Given** a fresh source, **when** OCR produces Markdown, metadata processes that Markdown, and interlinking changes the resulting record, **then** the final record has exactly three IDs in order, and they resolve to the OCR, metadata, and interlink invocations. Each entry is present before any Markdown references it.
2. **Given** a record eligible for an English-French link, **when** interlink adds that link, **then** the affected record retains its earlier references and ends with the ID of that invocation.
3. **Given** OCR Markdown with known references, **when** `clean` transforms its contents and metadata uses that cleaned output, **then** the final record resolves to the OCR, clean, and metadata invocations in that order.
4. **Given** two model-backed executions with identical arguments, default settings, an output-affecting configuration file, and a credential, **when** their entries are inspected, **then** they have different IDs and each entry shows the schema version, stage, UTC start time, redacted arguments, revision, input and output, provider, served model ID, effective settings, and checksum of the configuration used.
5. **Given** a metadata response that supplies its own `manifest_ref`, **when** the pipeline writes the Markdown record, **then** the field contains only the inherited references and the current metadata invocation ID.

### User Story 2 - Preserve lineage through reruns (Priority: P1)

A pipeline operator can resume work or regenerate a record and trust that its lineage reflects the content present in the new version.

**Why this priority.** An interrupted run or a rerun can leave several plausible histories for the same record.

**Independent Test.** Interrupt OCR after it saves some recognized pages, resume with those pages retained, and verify the completed record after metadata and a link-changing interlink run.

**Acceptance Scenarios**

1. **Given** a partial Markdown record with pages saved by one OCR invocation, **when** a second OCR invocation retains those pages and completes the record, metadata processes it, and interlink changes it, **then** the final Markdown contains exactly four IDs in order. All four resolve to entries for the original OCR, resumed OCR, metadata, and interlink invocations.
2. **Given** a previously enriched and linked record and its original OCR output, **when** metadata regenerates the record from that original output, **then** the regenerated record inherits the OCR output's references and appends the new metadata ID. The superseded metadata and interlink IDs are absent.
3. **Given** a linked record, **when** a second interlink run makes no changes, **then** the record and its ordered reference list stay the same and the second invocation has its own manifest entry. A processing run that skips the record also preserves its reference list.
4. **Given** legacy Markdown without `manifest_ref`, **when** metadata processes it and interlink subsequently changes it, **then** both stages succeed and the final record lists the new metadata and interlink IDs in order.
5. **Given** a record from an earlier OCR run, **when** OCR regenerates it from raw input and replaces all recognized pages, **then** the regenerated record contains only the replacement invocation's ID.
6. **Given** existing records and manifests, **when** an operator selects a dry run, **then** the run leaves the manifests and Markdown frontmatter as they were and creates neither a manifest nor new frontmatter.

### User Story 3 - Assemble and verify a release (Priority: P1)

A release maintainer can collect manifests from different stages and parallel jobs into a single release manifest. A researcher can verify any release reference from that manifest alone.

**Why this priority.** Release recipients need to audit records without access to the original processing directories.

**Independent Test.** Assemble a release from outputs and manifests produced in separate job directories, then verify the release before and after injecting a missing entry and a conflicting entry.

**Acceptance Scenarios**

1. **Given** records built by parallel jobs in separate directories and a stage manifest copied into two job bundles, **when** the release is assembled, **then** a single `manifest.jsonl` at the release root contains one entry per distinct invocation, and every record reference resolves there exactly once.
2. **Given** records with an ID absent from the collected manifests, **when** verification runs, **then** it reports the missing ID and each affected record's release-relative path, and the release fails verification.
3. **Given** different entries with the same ID in two job manifests, **when** collection runs, **then** it reports the shared ID, each conflicting source location, and the release-relative paths of records that reference the ID. The release fails verification.

### User Story 4 - Run stages without changing inputs (Priority: P1)

An operator can run every processing stage with the same input and output arguments, keep the input directories intact, and carry the source PDFs through to the release.

**Independent Test.** Run OCR, clean, metadata, and interlink against four distinct output directories. Compare input Markdown bytes before and after each stage. From the final record, resolve its relative PDF link and its provenance IDs.

**Acceptance Scenarios**

1. **Given** a nested collection containing a source PDF, **when** each stage is run as `archivatorium.py COMMAND IN_DIR OUT_DIR`, **then** the existing input Markdown is unchanged and each stage writes to its own output. On a filesystem that supports hard links, each staged PDF shares the original PDF's inode.
2. **Given** an input already carrying `collection/pdf/document.pdf`, **when** a downstream stage stages it, **then** it appears at `OUT_DIR/collection/pdf/document.pdf` beside `OUT_DIR/collection/document.md`. The output links use `[[pdf/document.pdf]]` and the path contains one `pdf/` level.
3. **Given** a metadata directory containing an unlinked pair, **when** interlinking writes to a separate release directory, **then** only the release records contain new links and interlink provenance. Processing that linked release into a new output preserves the document bytes and references when no linking changes are needed.
4. **Given** equal or overlapping input and output trees, **when** processing is requested, **then** the command stops before writing records, PDFs, or an invocation entry.
5. **Given** two jobs using the same final manifest directory, **when** they process documents in separate output directories, **then** both append directly to the single release manifest and their references resolve there.
6. **Given** a sequence of stages with distinct input and output directories and default manifest locations, **when** each stage uses the preceding stage's output, **then** the final output manifest resolves every record reference. Each stage preserves the input manifest and appends only entries that are new to its destination.

### Edge Cases

- A generated ID already exists in the destination manifest. Retry ID generation before recording the new invocation.
- A real invocation completes with every record skipped or is interrupted after entry persistence. Its entry remains available even if no record references it.
- A manifest cannot be persisted. The stage must withhold any Markdown write that would reference that invocation.
- Legacy partial OCR contains pages whose earlier invocation is unknown. A resume carries forward any known IDs and records its own contribution without inventing an ID for those pages.
- A parallel-job ID conflict is a verification failure even if currently unreferenced. Its diagnostic can identify both source entries without a record path.
- If the filesystem cannot make a PDF hard link, the stage copies the PDF. An existing output PDF with different contents is reported and preserved.
- An input manifest and the destination manifest can share invocation IDs. Identical entries remain single entries. If their contents conflict, processing stops before writing records and reports the ID and both manifest locations.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001** Every real execution of `ocr`, `clean`, `metadata`, and `interlink` MUST append exactly one invocation entry to its destination `manifest.jsonl`, regardless of how many documents the invocation updates. Previously recorded entries MUST remain intact.
- **FR-002** Every invocation MUST receive a random, 12-character lowercase hexadecimal `command_id`. Separate invocations MUST receive distinct IDs even when arguments match. If an ID is already present in the destination manifest, the invocation MUST generate a replacement. Concurrent writers to the same manifest MUST preserve distinct IDs and complete entries.
- **FR-003** Each new entry MUST record the schema version, command ID, stage, UTC start time, executed arguments, a shell-quoted command preserving the argument order, software revision, input and output locations or snapshot IDs, and relevant effective settings. For model calls, the entry MUST capture the provider, served model ID, and applicable effective OCR or metadata settings, including settings supplied by defaults. Each configuration file that affects output MUST be identified by a checksum of the version used. All recorded fields MUST exclude secret values. Entries created before the shell-quoted field was introduced remain valid.
- **FR-004** A stage MUST persist its invocation entry before writing any Markdown that references its ID. Document references MUST represent actual contributions to that version.
- **FR-005** Generated Markdown provenance MUST be stored in YAML frontmatter as an ordered list of command ID strings named `manifest_ref`, for example `manifest_ref: ["7c3e9a1f4d82", "a9b70c3d6e15", "d2f6408a9c31"]`. The pipeline MUST own the field and prevent model-generated metadata from supplying or overriding it. The field stays out of the document heading and metadata callout.
- **FR-006** OCR MUST record its own ID when it contributes recognized content. When a resumed OCR run retains previously recognized pages, it MUST preserve the known IDs that contributed to those pages in their existing order and append its own ID if it adds or replaces pages. Regeneration MUST derive lineage from the inputs and content actually retained.
- **FR-007** Metadata MUST inherit known references in order from the Markdown it uses and append its invocation ID when it generates a record. Clean MUST carry forward references for retained input and append its ID when its transformations contribute to the Markdown output.
- **FR-008** Interlink MUST append its invocation ID when it changes a document, including when it adds an English-French link. A skipped file or a no-op interlink pass MUST preserve the document's existing list, including its absence on legacy records.
- **FR-009** All stages MUST accept legacy Markdown that lacks `manifest_ref` where they accept Markdown as input. They MUST carry forward known references and record their own contributions when they write a changed version. A dry run MUST write neither manifest entries nor frontmatter.
- **FR-010** Release assembly MUST support collecting entries from separate stage directories or parallel jobs and publish one `manifest.jsonl` at the release root. It MUST merge identical entries with the same ID and report different entries with the same ID as conflicts.
- **FR-011** Release verification MUST check every `manifest_ref` against the root manifest and succeed only when each reference resolves to exactly one entry and there are no unresolved ID conflicts. Missing references and conflicts MUST be reported with the ID and every affected release record path. Conflict reports MUST also identify the source manifests and the location of each conflicting entry.
- **FR-012** The four processing commands MUST accept two positional directories in the order `COMMAND IN_DIR OUT_DIR`. The repository launcher `archivatorium.py` and installed `archivatorium` command MUST provide the same interface.
- **FR-013** Processing MUST use distinct, non-overlapping input and output trees, keep source Markdown bytes intact, and write transformed Markdown, indexes, and ancillary output outside the input tree. Markdown staged unchanged MUST be copied independently of its source.
- **FR-014** Each stage MUST carry source PDFs to the output, preserving relative collection directories and placing PDFs in `pdf/` beside the corresponding Markdown. Already-staged PDFs MUST reuse that layout. PDFs MUST be hard-linked when supported, with a copy fallback when hard links are unavailable. Different PDF contents at the same target MUST be reported without overwriting the existing PDF.
- **FR-015** The four commands MUST support a common release manifest directory independently of their document output directories. Parallel jobs that share this directory MUST append directly to the same `manifest.jsonl`. Merge remains available for releases assembled from separate manifests.
- **FR-016** Before staging records, each real invocation MUST carry the entries from `IN_DIR/manifest.jsonl`, when present, into its destination manifest without changing the source. It MUST preserve existing destination entries, deduplicate identical entries across the two manifests, and report conflicting IDs without overwriting either history. A shared manifest that already serves as both input and destination is already current.

### Key Entities *(include if feature involves data)*

- **Command invocation.** One processing run with an ID, revision, effective settings, and input and output identifiers. It can contribute to zero or more documents.
- **Document lineage.** The ordered IDs of invocations that contributed to a specific Markdown version.
- **Release manifest.** The single collection of invocation entries shipped at the release root, used to resolve references and check release integrity.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001** A researcher can recover all three contributing invocations from one fresh three-stage release record and all four from one resumed OCR release record, in the order they contributed, using the release alone.
- **SC-002** Across regeneration, skip, no-op interlink, and legacy scenarios, 100% of expected contributing IDs appear in order and zero superseded or unknown IDs appear.
- **SC-003** A release assembled from at least two parallel jobs resolves 100% of its document references exactly once, including when the same entry arrives in more than one job bundle.
- **SC-004** Verification reports every injected missing or conflicting ID and identifies all affected record paths. Release verification fails for either type of issue.
- **SC-005** The invocation checks account for one entry per real execution, zero entries and zero frontmatter writes per dry run, and zero exposed test secrets in the collected manifest.
- **SC-006** In the four-stage acceptance run, all input Markdown bytes remain intact, every stage's PDF has the expected relative layout, and all staged PDFs share the original inode on the test filesystem.

## Assumptions

- The fresh three-stage scenario uses OCR, metadata, and interlink. Clean is optional, and its invocation appears in document lineage when it contributes a transformation.
- Records that predate provenance remain valid. Their recorded lineage begins with the first known contribution.
- A release maintainer can supply all stage and job manifests needed to resolve references in the selected release records.
- Provenance is scoped to invocations, their settings, and their contribution to document versions.
