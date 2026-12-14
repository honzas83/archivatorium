# Tasks: Broaden LLM Limits

**Input**: Design documents in `specs/043-broaden-llm-limits/`

**Prerequisites**: [Plan](plan.md), [specification](spec.md), [research](research.md), [data model](data-model.md), [CLI contract](contracts/metadata-cli.md), and [validation guide](quickstart.md).

**Tests**: Use deterministic counters and fake providers for the specification's independent tests and exact boundaries. Keep live provider checks optional and use synthetic data for every case.

**Organization**: Tasks are grouped by user story after the shared foundation. Paths are relative to the repository root. `[P]` identifies work that can proceed alongside another task once the listed prerequisites are complete.

## Phase 1 — Setup

- [X] T001 Add the optional `model-tokenizer` extra for loading a local `tokenizer.json` in `pyproject.toml`, refresh `uv.lock`, and verify that the default install omits the optional dependency.

## Phase 2 — Shared foundation

**Purpose**: Establish one command-scoped budget for all three structured passes while preserving unbudgeted callers.

- [X] T002 [P] Add deterministic counting and range cases in `tests/unit/test_llm_budget.py` for 31,999, 32,000, and 32,001 tokens, multilingual and unspaced OCR text, literal special-token strings, normalization expansion, Unicode-safe prefix and suffix selection, unknown counting policy, and a budget too small for one character.
- [X] T003 [P] Extend `tests/contract/test_llm_client.py` for budgeted request assembly, including fixed correction overhead, serialized schema, final-payload recheck, and no repeated send after a terminal context rejection. Preserve the existing unbudgeted retry assertions.
- [X] T004 Implement the verified counting policies and Unicode source ranges in `archivatorium/services/llm_budget.py`. Load a supplied tokenizer once with truncation and padding disabled. Gate the normalized UTF-8 bound on verified model behavior and framing assumptions, and remeasure standalone candidate ranges.
- [X] T005 Add typed model evidence, pass budgets, the 32,000-token cap, safe coverage diagnostics, terminal sizing failures, and lazy thread-safe per-command caching in `archivatorium/services/llm_budget.py`. Keep source, prompt overhead, and the actual completion limit distinct.
- [X] T006 [P] Resolve Ollama capacity in `archivatorium/services/ollama_client.py` using configured, architecture, and loaded-context evidence. For an unresolved cold allocation, load with no document text and recheck once. Send the verified `num_ctx` and the planned finite `num_predict` on budgeted calls, and translate explicit context rejection into a sanitized terminal sizing failure. Cover warm, cold, unknown, and lower-capacity cases in `tests/unit/test_ollama_provider.py`.
- [X] T007 [P] Resolve e-INFRA capacity in `archivatorium/services/einfra_client.py` from positive deployment evidence. Scope the catalog fallback to the official endpoint and exact default model. Reserve 32,768 completion tokens unless a verified lower model limit applies, and keep the transmitted cap aligned with the reserve. Translate explicit context rejection into a sanitized terminal sizing failure. Cover official, custom, lower, and missing evidence in `tests/unit/test_einfra_provider.py`.
- [X] T008 [P] Use one assembly path for sizing and sending in `archivatorium/services/llm_client.py`. Account for the system instruction, rendered messages, structured schema, provider framing, completion reserve, and one bounded corrective retry instruction. Recheck every budgeted attempt and keep sensitive validation details out of its diagnostics.
- [ ] T009 Create and share the budget policy on the metadata CLI path in `archivatorium/services/llm_factory.py` and `archivatorium/cli.py`. Thread the same lazy policy into `archivatorium/processor_metadata.py` and `archivatorium/services/tagging_service.py`, including parallel document forks. Keep discovery out of dry runs, empty batches, and resume skips. Preserve unbudgeted compatibility for existing direct callers and keep OCR outside this path.
- [ ] T010 Route terminal sizing failures through the existing per-document failure reporting in `archivatorium/processor_metadata.py`. Preserve the retry and successful-result cache behavior for other failures, and distinguish a provider's context rejection from completion exhaustion.
- [ ] T011 Verify shared-policy behavior with fake providers in `tests/unit/test_metadata_concurrency.py` and `tests/integration/test_metadata_concurrency.py`, including one capacity-resolution sequence across parallel workers and ordered output commits.

**Checkpoint**: Shared sizing and provider translations pass their focused tests, with no change to legacy OCR requests.

## Phase 3 — User Story 1 (P1) · Extract metadata from more of the document

**Goal**: Use evidence beyond the old character cutoff while keeping the existing opening excerpt and date recovery strategy.

**Independent test**: With tagging stubbed, verify that a fit-sized document supplies identifying evidence after character 10,000. For an oversized document, verify a bounded opening excerpt and recover the official date from the separately sized ending excerpt when the primary result has no date.

- [ ] T012 [P] [US1] Extend `tests/unit/test_metadata_processor.py` and `tests/unit/test_metadata_reasoning.py` for full coverage, longest fitting source boundaries, Unicode preservation, same reasoning on the date pass, and preservation of primary metadata when date recovery fails. Replace the date fixture that relies on character count.
- [ ] T013 [P] [US1] Extend `tests/integration/test_metadata_command.py` with deterministic CLI cases at 31,999, 32,000, and 32,001 tokens and a date available only in the ending excerpt. Replace the old character-threshold fixture and assert the emitted metadata and captured source coverage.
- [ ] T014 [US1] Replace the primary metadata character slice with full-document or longest-fitting opening-range selection in `archivatorium/processor_metadata.py`. Include the actual filename, tag and entity hints, and primary schema in sizing and report whether an excerpt was used.
- [ ] T015 [US1] Replace the character-count trigger for date recovery in `archivatorium/processor_metadata.py`. Run the separately budgeted date pass only after the primary pass omitted source and returned no official date. Preserve the accepted primary result on failure or no recovered date.

**Checkpoint**: The metadata acceptance cases pass independently of tagging changes.

## Phase 4 — User Story 2 (P1) · Tag the whole document

**Goal**: Make one tagging request when the source fits and cover the full source with bounded overlapping windows otherwise.

**Independent test**: Stub primary metadata and tag 32,000- and 32,001-token documents. Verify one request at the boundary, ordered gap-free windows above it, and one combined result that retains final-window evidence and deduplicates overlapping tags.

- [ ] T016 [P] [US2] Extend `tests/unit/test_tagging_service.py` and `tests/unit/test_windowing_service.py` for the shared threshold, reduced allowances, Unicode and whitespace preservation, overlap with positive progress, final-window coverage, and a terminal sizing error in a boilerplate window.
- [ ] T017 [P] [US2] Extend `tests/integration/test_tagging_pass.py` to assert the captured requests and output tags, including an approved tag supported only by the final window and duplicate tags across windows.
- [ ] T018 [US2] Add allowance-driven window traversal to `archivatorium/services/windowing_service.py` using the shared counter and intact original source ranges. Shrink overlap when necessary for progress, avoid gaps and repeated encoding of the unused tail, and fail if one complete source character cannot fit.
- [ ] T019 [US2] Use the actual tagging schema, taxonomy, useful tags, source filename, and reuse hints to size both single-request and windowed tagging in `archivatorium/services/tagging_service.py`. Keep validation and aggregation, recheck each dispatched window, and propagate sizing failures without wrapping them as quality failures or accepting partial coverage.

**Checkpoint**: Tagging uses the same policy for the one-request decision and every subsequent window.

## Phase 5 — User Story 3 (P2) · Stay within the selected model's capacity

**Goal**: Expose model-aware sizing through the normal CLI and explain reduced coverage or a request that cannot be sized.

**Independent test**: Run the same long document against controlled high- and low-capacity providers, then an unknown-capacity provider. Verify smaller safe ranges and an explanation on the low-capacity run. Verify a safe no-send diagnostic for unknown capacity when no supported fallback exists.

- [ ] T020 [P] [US3] Extend `tests/integration/test_llm_provider_cli.py` for the tokenizer option's help, valid local file, invalid file, missing optional dependency, and default behavior. Add captured provider request cases for lower capacity, unknown capacity, and prompt overhead that leaves no room for source.
- [ ] T021 [P] [US3] Extend `tests/integration/test_metadata_command.py` for sanitized coverage and capacity diagnostics and unchanged output/resume behavior. Verify no capacity discovery on dry-run, an empty batch, or a fully skipped batch.
- [ ] T022 [US3] Wire the metadata-only `--llm-tokenizer-file` option in `archivatorium/cli.py` through the command-scoped policy in `archivatorium/services/llm_factory.py`. Report unreadable files, invalid tokenizer configuration, and missing optional support while keeping normal defaults and resume behavior.
- [ ] T023 [US3] Verify lower and unknown capacity cases through both real CLI workflow paths with fake transports in `tests/integration/test_llm_provider_cli.py` and `tests/integration/test_metadata_command.py`. Assert each dispatched request's source allowance and completion cap, no oversized retries, actionable diagnostics, and unchanged on-disk output formats.
- [ ] T024 [US3] Document the metadata option, 32,000 source-token cap, reduced model allowance, and local-tokenizer setup in `README.md`, matching `specs/043-broaden-llm-limits/contracts/metadata-cli.md`.

**Checkpoint**: Operators can distinguish full coverage, excerpts, windows, and failures to establish a safe allowance.

## Phase 6 — Polish and cross-cutting validation

- [ ] T025 Run the focused suite and native compatibility goldens in `tests/integration/test_ollama_compatibility.py` and `tests/unit/test_ocr_engine.py` using `specs/043-broaden-llm-limits/quickstart.md`. Verify that request changes are scoped to budgeted metadata and tagging.
- [ ] T026 Run Ruff lint and format checks, Flake8 with cognitive-complexity checking, strict mypy, and the credential-free pytest suite with coverage using `pyproject.toml`, `.flake8`, and the repository quality instructions. Record unrelated baseline failures separately.
- [ ] T027 Reconcile implementation and validation results with `specs/043-broaden-llm-limits/quickstart.md`. If authorized provider access and a matching tokenizer are available, run the synthetic smoke checks under `data/043-broaden-llm-limits/` and compare reported prompt usage where available. Record which provider checks ran and any findings on effective context or completion.

## Dependencies and execution order

```text
Setup → Shared foundation → US1 metadata → MVP validation
Shared foundation → US2 tagging
Shared foundation → US3 CLI option and fixtures
US1 + US2 + US3 CLI option and fixtures → US3 end-to-end capacity checks → Polish
```

| Tasks | Prerequisites |
|---|---|
| T002, T003 | None. These fixtures can be drafted while T001 is underway. |
| T004, T005 | T004 after T001 and T002. T005 after T004. |
| T006, T007, T008 | T005. T008 also follows T003. The three tasks can run together. |
| T009, T010, T011 | T009 after T006–T008. T010 and T011 follow T009 and touch different files. |
| T012, T013, T016, T017, T020, T021 | Foundation complete. T013 and T021 share a file and run in that order. |
| T014, T015 | T014 after T012–T013, then T015 after T014. |
| T018, T019 | T018 after T016. T019 after T017–T018. |
| T022, T023, T024 | T022 after T020. T023 after T015, T019, T021, and T022. T024 after T022. |
| T025, T026, T027 | T025 after the three stories. T026 after T025 to avoid concurrent coverage writes. T027 after T026. |

### Parallel examples

- **US1**: Draft T012 and T013 together in the metadata unit and CLI integration files.
- **US2**: Draft T016 and T017 together in the tagging unit and integration files. US1 and US2 implementation can proceed independently once the shared foundation is stable.
- **US3**: Draft T020 and T021 together once the US1 changes to `tests/integration/test_metadata_command.py` are settled. The CLI option can land before both workflows are complete. T023 verifies their combined behavior.

## Implementation strategy

1. Complete setup and the foundation, then deliver US1 as the first verified increment. Use fake capacity evidence and a deterministic counter to prove the metadata boundaries and date fallback.
2. Deliver US2 next as the second P1 increment. Complete US3's capacity and compatibility checks across the combined CLI path before calling the feature complete.
3. Stage only task paths and the relevant task checkboxes. Keep commits stable by committing failing-first regression cases with their corresponding fixes. Keep existing untracked items outside the index.
