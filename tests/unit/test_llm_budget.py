from concurrent.futures import ThreadPoolExecutor
from threading import Lock

import pytest

from archivatorium.services.llm_budget import (
    BudgetPolicy,
    ContextLimits,
    SizingError,
    conservative_counter,
)


@pytest.mark.parametrize("size", [31_999, 32_000, 32_001])
def test_document_limit_counts_source_separately(size):
    policy = BudgetPolicy(lambda: ContextLimits(50_000, 2_048), counter=len)
    budget = policy.for_pass("metadata", 2_000)
    text = "é界𐍈" * (size // 3) + "x" * (size % 3)

    assert budget.excerpt(text) == text[:32_000]
    assert budget.excerpt(text, tail=True) == text[-32_000:]


def test_evidence_and_counting_fail_closed():
    with pytest.raises(SizingError, match="tokenizer"):
        BudgetPolicy(lambda: ContextLimits(50_000, 2_048)).for_pass("metadata", 100)
    with pytest.raises(SizingError, match="no room"):
        BudgetPolicy(lambda: ContextLimits(1_000, 950), counter=len).for_pass("tagging", 50)


def test_conservative_count_preserves_original_text_and_accounts_for_gemma_spaces():
    count = conservative_counter("gemma4")
    assert count("é 界") == 8
    assert count("<|im_start|>") == 12
    assert conservative_counter("qwen3.8")("\u0344") == 4  # NFC expands the input.
    policy = BudgetPolicy(lambda: ContextLimits(9, 4), counter=count)
    budget = policy.for_pass("metadata", 1)
    assert budget.excerpt("é界") == "é"
    assert budget.excerpt("é界", tail=True) == "界"
    with pytest.raises(SizingError, match="one source character"):
        policy.for_pass("tagging", 3).excerpt("界")


def test_budget_shares_one_capacity_resolution_across_workers():
    lock = Lock()
    calls = 0

    def discover():
        nonlocal calls
        with lock:
            calls += 1
        return ContextLimits(40_000, 2_048)

    policy = BudgetPolicy(discover, counter=len)
    with ThreadPoolExecutor(max_workers=4) as executor:
        allowances = list(
            executor.map(lambda _: policy.for_pass("metadata", 256).allowance, range(16))
        )
    assert allowances == [32_000] * 16
    assert calls == 1


def test_local_tokenizer_ignores_saved_padding_and_truncation(tmp_path):
    tokenizers = pytest.importorskip("tokenizers")
    from archivatorium.services.llm_budget import load_tokenizer

    tokenizer = tokenizers.Tokenizer(
        tokenizers.models.WordLevel({"[UNK]": 0, "甲": 1, "𐍈": 2, "c": 3}, unk_token="[UNK]")
    )
    tokenizer.pre_tokenizer = tokenizers.pre_tokenizers.WhitespaceSplit()
    tokenizer.enable_truncation(max_length=1)
    tokenizer.enable_padding(length=8)
    path = tmp_path / "tokenizer.json"
    tokenizer.save(str(path))

    counter = load_tokenizer(path)
    budget = BudgetPolicy(lambda: ContextLimits(4, 2), counter=counter).for_pass("metadata", 0)
    assert counter("甲 𐍈 c") == 3
    assert budget.excerpt("甲 𐍈 c") == "甲 𐍈 "
    assert budget.excerpt("甲 𐍈 c", tail=True) == " 𐍈 c"
    path.write_text("private invalid tokenizer data")
    with pytest.raises(SizingError, match="Could not load a valid tokenizer") as error:
        load_tokenizer(path)
    assert "private invalid tokenizer data" not in str(error.value)
