# Implementation Plan: Broaden LLM Limits

**Branch**: `codex/043-broaden-llm-limits` | **Date**: 2026-12-14 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/043-broaden-llm-limits/spec.md`.

## Summary

Apply a 32,000-token source cap per metadata and tagging request. Add one command-scoped budget policy that accounts for the deployed model's total context, actual request overhead, and completion reserve. Use it for metadata's opening and date-fallback excerpts and for tagging's full-text and overlapping-window paths. Preserve existing CLI defaults, output formats, and batch behavior.

## Technical Context

**Language/Version**: Python 3.12 or later.

**Primary Dependencies**: Click, Pydantic, native Ollama client, OpenAI Python client for e-INFRA, and an optional `tokenizers` extra for a local model tokenizer. Existing `tiktoken` users can retain their current behavior outside the new budget path.

**Storage**: No new persisted data. Existing Markdown/frontmatter, tag fields, and resume behavior.

**Testing**: Deterministic pytest cases with injected counters and provider fixtures, plus coverage, Ruff, Flake8, and strict mypy. Opt-in smoke validation uses synthetic material under `data/043-broaden-llm-limits/`.

**Target Platform**: Existing macOS and Linux CLI environments with Ollama or e-INFRA.

**Project Type**: Single Python CLI application.

**Performance Goals**: One lazy capacity resolution sequence per active endpoint/model per command. Fit-sized tagging makes one logical extraction request. Overlapping windows advance through long documents with no gaps, avoiding repeated tokenization of the unconsumed document tail.

**Constraints**: 32,000 source tokens maximum, with a smaller effective allowance when needed. Source text stays in order and at intact Unicode boundaries. Budget-controlled calls reserve reasoning through the transmitted completion allowance. No capacity lookup for dry runs, empty batches, or fully skipped batches. No source text, provider response bodies, or credentials in budget diagnostics. OCR and unbudgeted callers keep their existing request options.

**Scale/Scope**: One CLI entry point, two providers, and three pass types. Parallel metadata work continues to use the current document concurrency limit and ordered output commits.

## Constitution Check

*Gate passed before research. All five principles rechecked after design.*

- **I. Quality-Driven Python Development — PASS.** Extend the typed request path and verify with the repository's linting, formatting, complexity, typing and coverage commands. Test source boundaries, provider translation, and retry behavior with controlled fixtures.
- **II. CLI-First Interface — PASS.** Keep the `metadata` entry point and include a metadata-only option to select a local tokenizer for deployments where exact counting is needed. No new command is required.
- **III. Recursive Directory Processing — PASS.** Discovery, relative paths, resume skips, and ordered output commits stay in their existing CLI paths.
- **IV. Data Isolation — PASS.** Generated synthetic cases use temporary test files and manual input and output remain under gitignored `data/`. Tests use fake provider data and require no live credentials.
- **V. Atomic Git Workflow — PASS.** Split shared sizing, workflow integration, and validation into small commits. Stage the path list for each task explicitly.

## Project Structure

### Documentation (this feature)

```text
specs/043-broaden-llm-limits/
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
└── contracts/
    └── metadata-cli.md
```

### Source Code (repository root)

```text
archivatorium/
├── cli.py
├── processor_metadata.py
└── services/
    ├── llm_budget.py
    ├── llm_client.py
    ├── llm_factory.py
    ├── ollama_client.py
    ├── einfra_client.py
    ├── tagging_service.py
    └── windowing_service.py
tests/
├── contract/
├── integration/
└── unit/
pyproject.toml
uv.lock
```

**Structure Decision**: Put shared budget and source range logic alongside the LLM services. Reuse the current provider adapters, facade, and window traversal. Scope new transport options to structured budgeted requests and avoid changing direct legacy callers that do not opt into this policy.

## Implementation Sequence

1. Add lazy, thread-safe deployed-context resolution and the model-matched and conservative counting paths. Establish fixtures for warm and cold Ollama, known and custom e-INFRA, missing limits, and optional tokenizer loading.
2. Expose one structured request assembly path for sizing and sending. Include the bounded retry instruction in budget calculations, enforce completion and context options at the transport, and route terminal capacity failures through the existing per-document failure reporting.
3. Replace the metadata character slices and date threshold. Reuse the existing successful-primary cache across tagging retries and pass the same command-scoped policy to parallel processor forks.
4. Calculate the tagging allowance after assembling the per-document schema and dynamic guidance. Use it for the one-request decision and overlapping window traversal. Keep tag validation and aggregation.
5. Verify the three source boundaries, lower-capacity behavior, safe retries, diagnostics, output/resume compatibility, and unchanged OCR goldens. Follow the [validation guide](quickstart.md) and [CLI contract](contracts/metadata-cli.md).

## Design Artifacts

- [Research and decisions](research.md)
- [Data model](data-model.md)
- [Metadata CLI contract](contracts/metadata-cli.md)
- [Validation quickstart](quickstart.md)
