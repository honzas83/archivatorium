# Validation Quickstart

Run from the repository root after implementation. Use Python 3.12 or later and the locked environment.

## Automated checks

```bash
uv sync --locked
uv run --locked pytest -q \
  tests/unit/test_llm_budget.py tests/unit/test_metadata_processor.py tests/unit/test_metadata_reasoning.py \
  tests/unit/test_tagging_service.py tests/unit/test_windowing_service.py \
  tests/unit/test_metadata_concurrency.py tests/contract/test_llm_client.py \
  tests/unit/test_ollama_provider.py tests/unit/test_einfra_provider.py \
  tests/integration/test_metadata_command.py tests/integration/test_tagging_pass.py \
  tests/integration/test_metadata_concurrency.py tests/integration/test_llm_provider_cli.py \
  tests/integration/test_ollama_compatibility.py
uv run --locked --extra model-tokenizer --with openpyxl pytest -m 'not live_einfra'
```

Run the repository quality gates with Ruff, Flake8 and its cognitive-complexity plugin, and mypy available in the active environment.

```bash
ruff check .
ruff format --check .
flake8 .
mypy .
```

Use a deterministic counter and fake transports for the exact boundary cases. Assert against captured requests as well as output files. Include lower and unknown model capacity, no room after overhead, tokenizer-unavailable behavior, multilingual and unspaced text, intact Unicode boundaries, one lookup sequence under concurrent document processing, bounded retry corrections, and absence of provider discovery on dry-run and resume skips. Verify that final-window-only tags survive aggregation and duplicate tags are handled by the existing policy.

## Optional end-to-end smoke check

Use an Ollama deployment with enough configured context to accommodate source plus the request overhead and completion allowance. For exact validation, supply a local tokenizer matching that deployment. Replace the example model and tokenizer path with a matching local pair. Keep manual inputs synthetic and inside the feature's ignored data directory.

```bash
uv sync --locked --extra model-tokenizer
mkdir -p data/043-broaden-llm-limits/input
uv run --locked --extra model-tokenizer python -m archivatorium.cli -v metadata \
  data/043-broaden-llm-limits/input data/043-broaden-llm-limits/output \
  --hierarchy-file topics/NATO_themes_v2.yaml \
  --tags-file topics/USEFUL_TAGS.yaml \
  --model gemma4:e4b-mlx \
  --llm-tokenizer-file /absolute/path/to/tokenizer.json
```

Place two controlled Markdown documents in the input directory before running. Put identifying evidence after character 10,000 but within a document that fits the allowance. In a separate document larger than the allowance, place metadata cues at the opening, the only official date near the end, and an approved tag cue in the final window. Inspect the mirrored Markdown and verbose coverage diagnostics. The first run should show full-text processing for the fit-sized document. The larger document should show a bounded opening excerpt and multiple tagging windows. In a controlled response with no primary date, confirm the date fallback reads the ending excerpt. Run again against the same output directory to verify resume skips both documents. Use the deterministic tests to assert exact counts and extraction outcomes independently of live model judgment.

For controlled e-INFRA smoke validation, use a fresh output directory and add `--llm-provider e-infra` with the existing authorized credential setup. Use synthetic data only. See the [CLI contract](contracts/metadata-cli.md) for sizing and diagnostics.

## Implementation validation

- The credential-free suite passed 571 tests with 91% overall coverage. The focused run passed 260 tests, including the native OCR request and output goldens.
- Flake8 and application-source mypy passed. Ruff formatting passed for the changed Python files. Repository-wide Ruff and mypy reported pre-existing findings, including the same four baseline mypy errors in test code.
- A local Ollama smoke run used `gemma4:e4b-mlx`, its installed tokenizer, and reasoning disabled. The 32,768-token runtime context reduced the per-request source allowance as expected. The larger synthetic document used an opening excerpt, recovered its official date from the ending excerpt, and was tagged in two windows. The provider reported a maximum of 30,519 prompt tokens across six requests, which fit with the 2,048-token completion allowance. Both outputs passed a byte-for-byte resume check without inference.
- Live e-INFRA validation was unavailable without credentials. The automated suite used a fake e-INFRA transport to check the request limits and capacity diagnostics.
