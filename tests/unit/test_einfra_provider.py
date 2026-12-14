from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from pydantic import BaseModel

from archivatorium.services.einfra_client import EinfraTransport
from archivatorium.services.llm_client import (
    GenerationOptions,
    LLMClient,
    LLMError,
    LLMErrorCategory,
    ModelMessage,
    ModelRequest,
    ReasoningDirective,
    StructuredResultContract,
)


class _Payload(BaseModel):
    value: str


def _completion(content: str | None, finish_reason: str = "stop") -> SimpleNamespace:
    return SimpleNamespace(
        id="request-safe",
        choices=[
            SimpleNamespace(
                finish_reason=finish_reason,
                message=SimpleNamespace(content=content, reasoning_content="PRIVATE"),
            )
        ],
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=20, total_tokens=30),
    )


def test_structured_request_uses_json_schema_and_reasoning_mapping() -> None:
    sdk = MagicMock()
    sdk.chat.completions.create.return_value = _completion('{"value":"ok"}')
    transport = EinfraTransport("secret", client=sdk)
    client = LLMClient(transport, default_model="qwen3.8-27b")

    result = client.extract_structured("prompt", _Payload, retries=0, think=False)

    assert result.value == "ok"
    kwargs = sdk.chat.completions.create.call_args.kwargs
    assert kwargs["model"] == "qwen3.8-27b"
    assert kwargs["reasoning_effort"] == "none"
    assert kwargs["max_completion_tokens"] == 32_768
    assert kwargs["temperature"] == 0
    assert kwargs["response_format"] == {
        "type": "json_schema",
        "json_schema": {
            "name": "_Payload",
            "schema": _Payload.model_json_schema(),
            "strict": True,
        },
    }
    assert kwargs["stream"] is False


@pytest.mark.parametrize(
    ("directive", "expected"),
    [
        (ReasoningDirective.disabled(), "none"),
        (ReasoningDirective.effort("low"), "low"),
        (ReasoningDirective.effort("medium"), "medium"),
        (ReasoningDirective.effort("high"), "high"),
    ],
)
def test_reasoning_mapping(directive: ReasoningDirective, expected: str) -> None:
    sdk = MagicMock()
    sdk.chat.completions.create.return_value = _completion("visible")
    request = ModelRequest(
        model="qwen3.8-27b",
        messages=(ModelMessage(role="user", text="prompt"),),
        reasoning=directive,
    )

    response = EinfraTransport("secret", client=sdk).generate(request)

    assert response.visible_text == "visible"
    assert sdk.chat.completions.create.call_args.kwargs["reasoning_effort"] == expected


def test_omitted_reasoning_does_not_send_provider_field() -> None:
    sdk = MagicMock()
    sdk.chat.completions.create.return_value = _completion("visible")
    request = ModelRequest(
        model="qwen3.8-27b",
        messages=(ModelMessage(role="user", text="prompt"),),
    )

    EinfraTransport("secret", client=sdk).generate(request)

    assert "reasoning_effort" not in sdk.chat.completions.create.call_args.kwargs


@pytest.mark.parametrize(
    ("content", "finish_reason", "category"),
    [
        ("partial", "length", LLMErrorCategory.TRUNCATED),
        (None, "stop", LLMErrorCategory.EMPTY_RESPONSE),
        ("", "stop", LLMErrorCategory.EMPTY_RESPONSE),
    ],
)
def test_incomplete_or_empty_response_is_never_success(
    content: str | None, finish_reason: str, category: LLMErrorCategory
) -> None:
    sdk = MagicMock()
    sdk.chat.completions.create.return_value = _completion(content, finish_reason)
    request = ModelRequest(
        model="qwen3.8-27b",
        messages=(ModelMessage(role="user", text="prompt"),),
    )

    with pytest.raises(LLMError) as raised:
        EinfraTransport("secret", client=sdk).generate(request)

    assert raised.value.category is category


def test_transient_failure_is_normalized_without_nested_retries() -> None:
    sdk = MagicMock()
    error = RuntimeError("temporary secret-bearing provider detail")
    error.status_code = 503  # type: ignore[attr-defined]
    sdk.chat.completions.create.side_effect = [error, _completion("visible")]
    request = ModelRequest(
        model="qwen3.8-27b",
        messages=(ModelMessage(role="user", text="prompt"),),
        options=GenerationOptions(output_tokens=99),
    )

    with pytest.raises(LLMError) as raised:
        EinfraTransport("secret", client=sdk).generate(request)

    assert raised.value.category is LLMErrorCategory.TRANSIENT
    assert "secret-bearing" not in str(raised.value)
    sdk.chat.completions.create.assert_called_once()


def test_authentication_failure_is_permanent_and_redacted() -> None:
    sdk = MagicMock()
    error = RuntimeError("Authorization: Bearer secret-token")
    error.status_code = 401  # type: ignore[attr-defined]
    sdk.chat.completions.create.side_effect = error
    request = ModelRequest(
        model="qwen3.8-27b",
        messages=(ModelMessage(role="user", text="prompt"),),
        structured_result=StructuredResultContract("payload", {}),
    )

    with pytest.raises(LLMError) as raised:
        EinfraTransport("secret-token", client=sdk).generate(request)

    assert raised.value.category is LLMErrorCategory.AUTHENTICATION
    assert raised.value.retryable is False
    assert "secret-token" not in str(raised.value)
    sdk.chat.completions.create.assert_called_once()


def _chunk(content: str | None = None, finish_reason: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        id="chunk-id",
        choices=[
            SimpleNamespace(
                finish_reason=finish_reason,
                delta=SimpleNamespace(content=content, reasoning_content="PRIVATE"),
            )
        ],
    )


def _vision_sdk(streams: list[object]) -> MagicMock:
    sdk = MagicMock()
    sdk.models.list.return_value = SimpleNamespace(data=[SimpleNamespace(id="qwen3.8-27b")])
    sdk.chat.completions.create.side_effect = streams
    return sdk


def test_streamed_image_request_encodes_mime_data_and_visible_chunks(tmp_path: Path) -> None:
    image = tmp_path / "page.png"
    image.write_bytes(b"PNG")
    sdk = _vision_sdk([[_chunk("PAGE "), _chunk("TEXT"), _chunk(None, "stop")]])
    request = ModelRequest(
        model="qwen3.8-27b",
        messages=(ModelMessage(role="user", text="transcribe", images=(image,)),),
        reasoning=ReasoningDirective.effort("low"),
        delivery="incremental",
    )

    response = EinfraTransport("secret", client=sdk).generate(request)

    assert response.visible_text == "PAGE TEXT"
    assert "PRIVATE" not in response.visible_text
    kwargs = sdk.chat.completions.create.call_args.kwargs
    assert kwargs["stream"] is True
    assert kwargs["max_completion_tokens"] == 16384
    assert kwargs["messages"] == [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "transcribe"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,UE5H"}},
            ],
        }
    ]


def test_capability_is_looked_up_once_per_transport(tmp_path: Path) -> None:
    image = tmp_path / "page.jpg"
    image.write_bytes(b"JPEG")
    sdk = _vision_sdk(
        [
            [_chunk("ONE"), _chunk(None, "stop")],
            [_chunk("TWO"), _chunk(None, "stop")],
        ]
    )
    request = ModelRequest(
        model="qwen3.8-27b",
        messages=(ModelMessage(role="user", text="ocr", images=(image,)),),
        delivery="incremental",
    )
    transport = EinfraTransport("secret", client=sdk)

    assert transport.generate(request).visible_text == "ONE"
    assert transport.generate(request).visible_text == "TWO"
    sdk.models.list.assert_called_once_with()


def test_unknown_model_fails_before_image_transmission(tmp_path: Path) -> None:
    image = tmp_path / "page.png"
    image.write_bytes(b"PNG")
    sdk = MagicMock()
    sdk.models.list.return_value = SimpleNamespace(data=[])
    request = ModelRequest(
        model="missing-model",
        messages=(ModelMessage(role="user", text="ocr", images=(image,)),),
        delivery="incremental",
    )

    with pytest.raises(LLMError) as raised:
        EinfraTransport("secret", client=sdk).generate(request)

    assert raised.value.category is LLMErrorCategory.UNKNOWN_MODEL
    sdk.chat.completions.create.assert_not_called()


def test_known_text_only_model_fails_before_image_transmission(tmp_path: Path) -> None:
    image = tmp_path / "page.png"
    image.write_bytes(b"PNG")
    sdk = MagicMock()
    sdk.models.list.return_value = SimpleNamespace(
        data=[SimpleNamespace(id="text-model", capabilities={"vision": False})]
    )
    request = ModelRequest(
        model="text-model",
        messages=(ModelMessage(role="user", text="ocr", images=(image,)),),
        delivery="incremental",
    )

    with pytest.raises(LLMError) as raised:
        EinfraTransport("secret", client=sdk).generate(request)

    assert raised.value.category is LLMErrorCategory.UNSUPPORTED_CAPABILITY
    sdk.chat.completions.create.assert_not_called()


def test_interrupted_stream_discards_partial_content_before_retry(tmp_path: Path) -> None:
    image = tmp_path / "page.png"
    image.write_bytes(b"PNG")

    def interrupted() -> Iterator[SimpleNamespace]:
        yield _chunk("DISCARD")
        raise ConnectionError("stream interrupted")

    sdk = _vision_sdk([interrupted(), [_chunk("RECOVERED"), _chunk(None, "stop")]])
    request = ModelRequest(
        model="qwen3.8-27b",
        messages=(ModelMessage(role="user", text="ocr", images=(image,)),),
        delivery="incremental",
    )

    transport = EinfraTransport("secret", client=sdk)
    with pytest.raises(LLMError):
        transport.generate(request)
    response = transport.generate(request)

    assert response.visible_text == "RECOVERED"
    assert "DISCARD" not in response.visible_text
    assert sdk.chat.completions.create.call_count == 2


def test_stream_without_terminal_finish_is_not_accepted(tmp_path: Path) -> None:
    image = tmp_path / "page.png"
    image.write_bytes(b"PNG")
    sdk = _vision_sdk([[_chunk("PARTIAL")]] * 3)
    request = ModelRequest(
        model="qwen3.8-27b",
        messages=(ModelMessage(role="user", text="ocr", images=(image,)),),
        delivery="incremental",
    )

    with pytest.raises(LLMError) as raised:
        EinfraTransport("secret", client=sdk).generate(request)

    assert raised.value.category is LLMErrorCategory.INTERRUPTED
    assert "PARTIAL" not in str(raised.value)


def test_stream_length_finish_is_reported_as_truncated(tmp_path: Path) -> None:
    image = tmp_path / "page.png"
    image.write_bytes(b"PNG")
    sdk = _vision_sdk([[_chunk("PARTIAL"), _chunk(None, "length")]])
    request = ModelRequest(
        model="qwen3.8-27b",
        messages=(ModelMessage(role="user", text="ocr", images=(image,)),),
        delivery="incremental",
    )

    with pytest.raises(LLMError) as raised:
        EinfraTransport("secret", client=sdk).generate(request)

    assert raised.value.category is LLMErrorCategory.TRUNCATED


def test_output_allowance_above_model_capability_fails_before_transmission(
    tmp_path: Path,
) -> None:
    image = tmp_path / "page.png"
    image.write_bytes(b"PNG")
    sdk = _vision_sdk([])
    request = ModelRequest(
        model="qwen3.8-27b",
        messages=(ModelMessage(role="user", text="ocr", images=(image,)),),
        options=GenerationOptions(output_tokens=32769),
        delivery="incremental",
    )

    with pytest.raises(LLMError) as raised:
        EinfraTransport("secret", client=sdk).generate(request)

    assert raised.value.category is LLMErrorCategory.CONFIGURATION
    sdk.chat.completions.create.assert_not_called()


@pytest.mark.parametrize("workflow", ["ocr", "metadata"])
@pytest.mark.parametrize("status", [400, 401, 429, 503])
@pytest.mark.parametrize("recover", [False, True])
def test_model_operations_have_one_five_attempt_budget(
    tmp_path, monkeypatch, workflow, status, recover
):
    from archivatorium.ocr_engine import OCREngine

    sleep = MagicMock()
    monkeypatch.setattr("time.sleep", sleep)
    image = tmp_path / "page.png"
    image.write_bytes(b"PNG")
    error = RuntimeError("private provider details")
    error.status_code = status  # type: ignore[attr-defined]
    error.response = SimpleNamespace(headers={"retry-after": "7"})  # type: ignore[attr-defined]
    success = (
        [_chunk("Recovered"), _chunk(None, "stop")]
        if workflow == "ocr"
        else _completion('{"value":"Recovered"}')
    )
    sdk = _vision_sdk([error] * 4 + [success if recover else error])
    client = LLMClient(EinfraTransport("secret", client=sdk), "qwen3.8-27b")

    def run():
        if workflow == "ocr":
            return OCREngine(llm_client=client, model="qwen3.8-27b").ocr_single_page(image)
        return client.extract_structured("prompt", _Payload).value

    if recover:
        assert run() == "Recovered"
    else:
        with pytest.raises(LLMError):
            run()

    assert sdk.chat.completions.create.call_count == 5
    assert sleep.call_count == 4
    if status in (429, 503):
        assert all(call.args == (7.0,) for call in sleep.call_args_list)
    calls = sdk.chat.completions.create.call_args_list
    assert all(call == calls[0] for call in calls)


def test_metadata_capacity_scopes_catalog_fallback_to_official_endpoint():
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from archivatorium.services.llm_budget import SizingError

    sdk = MagicMock()
    sdk.models.list.return_value = SimpleNamespace(data=[SimpleNamespace(id="qwen3.8-27b")])
    official = EinfraTransport("secret", client=sdk)
    assert official.metadata_context("qwen3.8-27b").total == 262144

    custom = EinfraTransport("secret", base_url="https://example.test/v1/", client=sdk)
    with pytest.raises(SizingError, match="context"):
        custom.metadata_context("qwen3.8-27b")

    model = sdk.models.list.return_value.data[0]
    model.capabilities = {"context_length": 32000, "maximum_output_tokens": 4096}
    limits = custom.metadata_context("qwen3.8-27b")
    assert (limits.total, limits.completion, limits.tokenizer_family) == (32000, 4096, None)
    assert official.metadata_context("qwen3.8-27b").total == 32000


def test_budgeted_remote_context_rejection_does_not_repeat_payload():
    from unittest.mock import MagicMock

    from archivatorium.models.metadata import MetadataSchema
    from archivatorium.services.llm_budget import BudgetPolicy, ContextLimits, SizingError
    from archivatorium.services.llm_client import LLMClient, structured_budget

    exc = RuntimeError("response body")
    exc.status_code = 400  # type: ignore[attr-defined]
    exc.code = "context_length_exceeded"  # type: ignore[attr-defined]
    sdk = MagicMock()
    sdk.chat.completions.create.side_effect = exc
    client = LLMClient(EinfraTransport("secret", client=sdk), "model")
    policy = BudgetPolicy(lambda: ContextLimits(65_536, 2048), counter=len)
    budget = structured_budget(policy, "metadata", "", MetadataSchema)

    with pytest.raises(SizingError, match="e-INFRA rejected") as error:
        client.extract_structured("request", MetadataSchema, budget=budget)

    assert "response body" not in str(error.value)
    sdk.chat.completions.create.assert_called_once()
