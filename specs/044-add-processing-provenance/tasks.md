---
description: "Implementation tasks for auditable processing provenance"
---

# Tasks — Auditable Processing Provenance

**Input** [Specification](spec.md), [plan](plan.md), [research](research.md), [data model](data-model.md), [processing contract](contracts/pipeline-provenance.md), [release contract](contracts/release-manifest-cli.md), and [quickstart](quickstart.md).

**Tests** The specification calls for acceptance scenarios. Write the focused tests and confirm that they expose the missing behavior before implementing it. Use synthetic inputs and stub providers.

## Format

Each task uses `- [ ] Tnnn [P?] [USn?] Description`. A `[P]` task can run alongside the tasks listed in the parallel examples once its prerequisites are complete. Paths are relative to the repository root.

## Phase 1 — Setup

- [X] T001 Confirm the Python environment in `pyproject.toml` and establish a baseline with `tests/integration/test_ocr_cli.py`, `tests/integration/test_metadata_command.py`, and `tests/integration/test_interlink_cli.py`. Identify the existing mock and bilingual fixture paths for reuse.

## Phase 2 — Foundational

- [X] T002 Specify manifest storage and invocation invariants in `tests/unit/test_provenance.py`. Cover exact schema types, forced ID collision, identical-argument invocations, competing processes on one manifest, write failure, secret redaction, and one publication across worker threads.
- [X] T003 [P] Implement the versioned entry model and shared parsing and validation rules in `archivatorium/services/provenance.py`, including strict ID, UTC timestamp, stage, revision, model identity, and configuration digest validation.
- [X] T004 [P] Add ordered lineage read and serialization support in `archivatorium/utils/metadata.py`. Distinguish absent or malformed frontmatter provenance and legacy OCR page delimiters. Ensure digits-only IDs round-trip as strings and pass lineage to YAML separately from model metadata.
- [X] T005 Implement stable sibling locking, ID allocation and collision retry under lock, and failure-safe manifest publication in `archivatorium/services/provenance.py`. Preserve the existing manifest byte prefix, synchronize the new file and directory, and expose publication errors before records can reference the ID.
- [X] T006 Implement the shared invocation context in `archivatorium/services/provenance.py`. Capture callback start in UTC, guard publish-once and model identity across workers, and finalize real invocations that contributed no Markdown. Sanitize canonical supplied arguments and effective settings, compute Git revision or source fingerprint, and provide SHA-256 helpers for configuration bytes actually consumed.

## Phase 3 — User Story 1 — Trace a generated record (P1, MVP)

**Goal** A researcher can trace a fresh record to its exact contributing commands.

**Independent test** Process an English/French fixture through OCR, metadata, and interlink. Resolve the three IDs in order, and check model/configuration details and redaction in the corresponding stage manifests. Run the clean variation and resolve its added contribution.

### Tests

- [X] T007 [P] [US1] Add processing contract tests in `tests/contract/test_pipeline_provenance.py` for one entry per real invocation, distinct IDs for identical arguments, durable entry availability at the attributed write, effective settings and exact configuration digests, redaction, provider-reported model identity with fallback, and CLI failure on manifest publication errors.
- [X] T008 [P] [US1] Add fresh-run and clean-path acceptance tests in `tests/integration/test_processing_provenance.py` using stub providers. Check the three stages, bilingual links on the affected records, clean's change versus copy behavior, and rejection of model-supplied `manifest_ref`.

### Implementation

- [X] T009 [P] [US1] Carry a served model ID through `archivatorium/services/llm_client.py`, `archivatorium/services/ollama_client.py`, and `archivatorium/services/einfra_client.py` for native and structured Ollama and complete and streamed e-INFRA responses. Connect response observation to the invocation context and exclude inconsistent responses before using their content.
- [X] T010 [P] [US1] Integrate the context into `archivatorium/ocr_engine.py` for fresh publication. Attach the ID to recognized content, use the resolved profile and generation settings, and keep the optional context compatible with existing direct callers.
- [X] T011 [P] [US1] Integrate clean in `archivatorium/core.py` and `archivatorium/processor.py`. Parse the actual filter bytes used and digest them. Wrap and filter only the body, compare it before adding lineage, and preserve inherited frontmatter on an unchanged copy.
- [X] T012 [P] [US1] Integrate metadata output in `archivatorium/processor_metadata.py` and reserve manifest, lock, and temporary artifacts in the mirroring path in `archivatorium/utils/files.py`. Read lineage from the selected input before reconciliation, exclude it from extraction, tags, and callouts, share the context across forks, and publish before the existing atomic record write.
- [X] T013 [P] [US1] Integrate interlink in `archivatorium/services/interlinking_service.py`. Capture the digest of the actual default or custom unifications bytes used, append the ID on normal document changes including language-version links, and atomically replace the changed record so hard-linked upstream copies keep their original content.
- [X] T014 [US1] Wire `ocr` and `metadata` callbacks in `archivatorium/cli.py` to one context per real invocation, including empty inputs and handled failures. Keep metadata dry runs outside the context. Use provider and budget resolution in `archivatorium/services/llm_factory.py` and `archivatorium/services/llm_budget.py` for actual settings. Capture taxonomy, tags, optional tokenizer, and effective vault template digests through their consumption paths in `archivatorium/services/tagging_service.py`, `archivatorium/services/llm_budget.py`, and `archivatorium/utils/files.py`. Propagate persistence failures to the CLI.
- [X] T015 [US1] Wire `clean` and `interlink` in `archivatorium/cli.py` to one context per real invocation, including jobs with no attributed outputs. Keep existing dry runs outside the context. Capture resolved settings and configured locations and propagate manifest publication errors. Run the US1 scenarios in `tests/integration/test_processing_provenance.py`.

## Phase 4 — User Story 2 — Preserve lineage through reruns (P1)

**Goal** Reruns identify the contributions retained in the current record.

**Independent test** Interrupt a real OCR CLI run after its first recognized page, resume it using the checkpoint, enrich it, then interlink it. Verify the retained first page and resolve both OCR IDs, the metadata ID, and the interlink ID in order. Check overwrite, skip, no-op, legacy, regeneration, and dry-run behavior with deterministic fixtures.

### Tests

- [X] T016 [US2] Add rerun scenarios to `tests/integration/test_processing_provenance.py`. Interrupt on page two and assert that the saved first page resolves to the first OCR entry before resuming. Verify the exact four final references. Cover legacy partial OCR, headerless regeneration, metadata overwrite from original OCR, legacy Markdown, byte-identical skips and repeated interlink, and unchanged provenance during dry runs on both new and existing destinations.

### Implementation

- [X] T017 [P] [US2] Extend resume and exception checkpoints in `archivatorium/ocr_engine.py` and `archivatorium/markdown_parser.py`. Preserve known IDs for retained recognized pages, append the current ID only when new recognized content survives, and leave all-skipped files byte-identical. Drop prior checkpoint IDs on full regeneration and treat legacy pages as unknown.
- [X] T018 [P] [US2] Complete rebuild and skip behavior in `archivatorium/processor_metadata.py`. Keep existing destination IDs out of overwrite lineage and preserve skipped and unchanged mirrored records. Accept inputs without lineage.
- [X] T019 [P] [US2] Complete idempotence in `archivatorium/services/interlinking_service.py`. Determine changes before injecting provenance. Leave repeated no-op records byte-identical, including legacy records with no field, while the invocation still gets one entry.
- [X] T020 [P] [US2] Add `ocr --dry-run` in `archivatorium/cli.py` and exercise the dry-run bypass across all four callbacks. Preview OCR candidates without provider or output access. Keep clean's existing reporting behavior and prevent manifest, lock, and frontmatter writes during dry runs.

## Phase 5 — User Story 3 — Assemble and verify a release (P1)

**Goal** A maintainer can build a single release manifest from distinct stage or job manifests. A researcher can verify the packaged release on its own.

**Independent test** Merge two job manifests and an equal copy against a staged release. Verify the release, then inject one missing ID and one conflict and check ID, manifest location, and record path diagnostics. Check that failed merge does not replace a valid root.

### Tests

- [X] T021 [P] [US3] Write `tests/contract/test_release_manifest.py` for both CLI commands, including deterministic merge order, existing root history, equal-copy deduplication, conflicting and malformed entries, duplicate root lines, missing references, nested manifests, malformed versus absent lineage, exit codes, and preservation of the prior root on failure.
- [X] T022 [P] [US3] Add the parallel-job release scenario to `tests/integration/test_processing_provenance.py`. Collect separate job outputs and a copied entry, then verify using only the packaged tree. Reuse the resumed OCR fixture to resolve its four IDs against a release manifest.

### Implementation

- [X] T023 [P] [US3] Build recursive record scanning and validation in `archivatorium/services/release_manifest.py`. Validate the root manifest and all packaged Markdown, require exactly one entry per referenced ID, and aggregate findings with manifest paths and line numbers and all release-relative record paths.
- [X] T024 [US3] Implement collection in `archivatorium/services/release_manifest.py`. Include the existing root implicitly, compare full parsed entries, report referenced and unreferenced conflicts, and preserve source order and the existing root prefix. Validate before atomic publication under the root lock.
- [X] T025 [US3] Register `archivatorium manifest merge` and `archivatorium manifest verify` in `archivatorium/cli.py`. Route counts to stdout and sanitized findings to stderr, with the documented exit codes. Run `tests/contract/test_release_manifest.py` and the parallel-job acceptance test in `tests/integration/test_processing_provenance.py`.

## Phase 6 — Polish and cross-cutting validation

- [X] T026 Document stage manifest locations, OCR preview, document lineage, and release commands in `README.md`. Align the documented test paths and release smoke commands in `specs/044-add-processing-provenance/quickstart.md` with the implementation.
- [X] T027 Run the targeted acceptance tests and existing stage regressions listed in `specs/044-add-processing-provenance/quickstart.md`. Check all six requested scenarios and the additional tests for concurrency, redaction, and failed manifest publication.
- [X] T028 Run the lint, formatting, complexity, typing, pytest, and coverage checks from `.specify/memory/constitution.md` and `specs/044-add-processing-provenance/quickstart.md`. Fix feature-related failures and verify that commits contain only relevant paths.

## Phase 7 — User Story 4 — Run stages without changing inputs (P1)

- [X] T029 [US4] Provide the checkout launcher in `archivatorium.py` and require separate input and output trees for all four stages in `archivatorium/cli.py`.
- [X] T030 [US4] Carry PDFs through a single `pdf/` level and copy unchanged Markdown independently in `archivatorium/utils/files.py`. Use the shared staging behavior in `archivatorium/cli.py`, `archivatorium/core.py`, and `archivatorium/processor_metadata.py`.
- [X] T031 [US4] Write linked records and fresh indexes to the target vault in `archivatorium/cli.py`, `archivatorium/services/interlinking_service.py`, and `archivatorium/services/indexing_service.py`. Verify input preservation and PDF staging in `tests/integration/test_processing_provenance.py`, `tests/integration/test_interlink_cli.py`, and `tests/integration/test_mirroring.py`.
- [X] T032 [US4] Carry prior invocation entries into the stage manifest before writing records in `archivatorium/services/provenance.py` and `archivatorium/cli.py`. Check conflict handling, repeat runs, and final release verification in `tests/contract/test_pipeline_provenance.py` and `tests/integration/test_processing_provenance.py`.

## Dependencies and execution order

```text
Setup → Foundation → US1 fresh recording → US2 rerun lineage ──┐
                   └→ US3 release service and contract ────────┴→ acceptance and quality gates
```

- **Foundation.** T002 follows T001. T003 and T004 can run together. T005 follows T003. T006 follows T005. Implementation in each story starts after the foundation and that story's test definitions.
- **US1.** T007 and T008 can run together. T009–T013 can run together after both tests are defined. T014 follows T009, T010, and T012, and T015 follows T011, T013, and T014. T014 and T015 edit the same CLI file.
- **US2.** T016 follows US1. T017–T020 can run together after T016. All four must finish for rerun acceptance.
- **US3.** T021 can start after the foundation. T023 and T024 can run against synthetic manifests once T021 is defined, in that order. T022 follows T016 because it extends the same integration file and fixtures. T025 follows T020, T022, and T024. Run the resumed-release assertions once T017–T020 and T025 are complete.
- **Polish.** T026, T027, and T028 close the original provenance work.
- **US4.** The staged-output follow-up builds on the original work. T029 and T030 establish the interface and layout before T031 uses them for interlink output.

## Parallel examples

| Story | Concurrent work once prerequisites are complete |
| --- | --- |
| US1 | Write the processing contract tests (T007) alongside the fresh-run acceptance fixtures (T008). Then implement provider observation, OCR, clean, metadata, and interlink in their separate modules (T009–T013). |
| US2 | Implement OCR checkpoint lineage (T017), metadata rebuild behavior (T018), interlink idempotence (T019), and CLI dry-run bypass (T020) in separate modules. |
| US3 | Define release CLI contract tests (T021) while the pipeline journey tests run in the integration module. When T021 and T016 are complete, develop standalone release validation (T023) alongside the parallel-job fixture extension (T022). |

## Implementation strategy

1. **MVP.** Complete setup, the shared foundation, and US1. Demonstrate a fresh, linked record with three resolvable IDs and the optional clean contribution.
2. **Rerun support.** Complete US2 and demonstrate the exact four resolved IDs after a real interruption and resume, plus correct lineage after metadata regeneration.
3. **Release readiness.** Complete US3 and confirm a packaged release verifies independently and fails with actionable diagnostics for injected missing IDs and conflicts. The full feature requires all three P1 stories.
4. **Finish.** Run the acceptance and repository quality gates. Commit in small logical increments with explicit path lists.
