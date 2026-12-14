from collections.abc import Iterable
from pathlib import Path
from unittest.mock import patch

import pytest
from pydantic import BaseModel

from archivatorium.services.llm_client import (
    CompletionState,
    GenerationOptions,
    LLMClient,
    LLMError,
    LLMErrorCategory,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    ReasoningDirective,
)
from archivatorium.services.llm_factory import LLMCommand, ModelConnection


class _Result(BaseModel):
    value: str


class _FakeTransport:
    provider = "e-infra"

    def __init__(self, responses: Iterable[ModelResponse | Exception]) -> None:
        self.responses = iter(responses)
        self.requests: list[ModelRequest] = []

    def generate(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        response = next(self.responses)
        if isinstance(response, Exception):
            raise response
        return response


def test_generate_text_passes_immutable_request_and_visible_response() -> None:
    expected = ModelResponse(visible_text="visible", finish_state=CompletionState.COMPLETE)
    transport = _FakeTransport([expected])
    client = LLMClient(transport, default_model="model")
    request = ModelRequest(
        model="model",
        messages=(ModelMessage(role="user", text="prompt", images=(Path("page.png"),)),),
        options=GenerationOptions(output_tokens=32),
        reasoning=ReasoningDirective.disabled(),
    )

    assert client.generate_text(request) == expected
    assert transport.requests == [request]


def test_extract_structured_builds_existing_prompt_and_validates() -> None:
    transport = _FakeTransport(
        [ModelResponse(visible_text='{"value":"ok"}', finish_state=CompletionState.COMPLETE)]
    )
    client = LLMClient(transport, default_model="default")

    result = client.extract_structured("original", _Result, retries=0, think="low")

    assert result == _Result(value="ok")
    request = transport.requests[0]
    assert request.model == "default"
    assert request.reasoning == ReasoningDirective.effort("low")
    assert request.options.temperature == 0
    assert request.structured_result is not None
    assert request.messages[0].text == (
        "You are a specialized metadata extraction assistant. "
        "Extract requested fields accurately and respond strictly in JSON format matching the schema."
    )
    assert request.messages[1].text.startswith(
        'original\n\nStrictly follow this JSON schema:\n{\n  "properties"'
    )


def test_extract_structured_retries_only_validation_and_keeps_semantics() -> None:
    transport = _FakeTransport(
        [
            ModelResponse(visible_text="[]", finish_state=CompletionState.COMPLETE),
            ModelResponse(
                visible_text='```json\n{"value":"fixed"}\n```',
                finish_state=CompletionState.COMPLETE,
            ),
        ]
    )
    client = LLMClient(transport, default_model="default")

    result = client.extract_structured(
        "original", _Result, retries=1, model="override", think=False
    )

    assert result.value == "fixed"
    assert len(transport.requests) == 2
    first, second = transport.requests
    assert first.model == second.model == "override"
    assert first.reasoning == second.reasoning == ReasoningDirective.disabled()
    assert first.options == second.options
    assert "IMPORTANT: Previous response failed validation:" not in first.messages[1].text
    assert "IMPORTANT: Previous response failed validation:" in second.messages[1].text


def test_transport_errors_retry_without_changing_prompt() -> None:
    error = LLMError(LLMErrorCategory.AUTHENTICATION, "Authentication failed", retryable=False)
    transport = _FakeTransport([error] * 5)
    client = LLMClient(transport, default_model="default")

    with (
        patch("archivatorium.services.llm_client.time.sleep"),
        pytest.raises(LLMError) as raised,
    ):
        client.extract_structured("original", _Result)

    assert raised.value is error
    assert len(transport.requests) == 5
    assert all(request == transport.requests[0] for request in transport.requests)


def test_connection_representation_and_normalized_error_do_not_expose_secret() -> None:
    connection = ModelConnection(
        provider="e-infra",
        command=LLMCommand.METADATA,
        endpoint="https://llm.ai.e-infra.cz/v1/",
        model="qwen3.8-27b",
        credential_source="environment",
        secret="never-display-this-token",
    )
    error = LLMError(
        LLMErrorCategory.AUTHENTICATION,
        "e-INFRA authentication failed",
        retryable=False,
    )

    assert "never-display-this-token" not in repr(connection)
    assert "never-display-this-token" not in str(error)
    assert "Authorization" not in str(error)


@pytest.mark.parametrize("recover", [False, True])
def test_request_and_validation_failures_share_five_attempts(recover):
    from pydantic import ValidationError

    error = LLMError(LLMErrorCategory.INVALID_REQUEST, "invalid_request", retryable=False)
    invalid = ModelResponse("{}", CompletionState.COMPLETE)
    valid = ModelResponse('{"value":"ok"}', CompletionState.COMPLETE)
    transport = _FakeTransport([error, invalid, error, invalid, valid if recover else invalid])
    client = LLMClient(transport, "model")

    with patch("archivatorium.services.llm_client.time.sleep") as sleep:
        if recover:
            assert client.extract_structured("prompt", _Result).value == "ok"
        else:
            with pytest.raises(ValidationError):
                client.extract_structured("prompt", _Result)

    assert len(transport.requests) == 5
    assert sleep.call_count == 2
    prompts = [request.messages[1].text for request in transport.requests]
    assert [
        prompt.count("IMPORTANT: Previous response failed validation:") for prompt in prompts
    ] == [0, 0, 1, 1, 2]


def test_budgeted_request_rechecks_prompt_and_uses_one_safe_retry_instruction(caplog):
    from archivatorium.services.llm_budget import BudgetPolicy, ContextLimits
    from archivatorium.services.llm_client import structured_budget

    invalid = ModelResponse('{"value":{"private":"DO_NOT_LOG"}}', CompletionState.COMPLETE)
    valid = ModelResponse('{"value":"ok"}', CompletionState.COMPLETE)
    transport = _FakeTransport([invalid, invalid, valid])
    client = LLMClient(transport, default_model="model")
    policy = BudgetPolicy(lambda: ContextLimits(4096, 512), counter=len)
    budget = structured_budget(policy, "metadata", "", _Result)
    assert client.extract_structured("archive text", _Result, budget=budget).value == "ok"

    first, second, third = transport.requests
    assert second == third
    assert first.options.output_tokens == 512
    assert first.options.context_tokens == 4096
    assert "DO_NOT_LOG" not in second.messages[1].text
    assert "DO_NOT_LOG" not in caplog.text
    assert "Previous response failed validation" in second.messages[1].text


def test_capacity_failure_does_not_send_or_retry():
    from archivatorium.services.llm_budget import BudgetPolicy, ContextLimits, SizingError
    from archivatorium.services.llm_client import structured_budget

    transport = _FakeTransport([SizingError("provider rejected requested context")])
    client = LLMClient(transport, default_model="model")
    budget = structured_budget(
        BudgetPolicy(lambda: ContextLimits(4096, 512), counter=len),
        "tagging",
        "",
        _Result,
    )
    with pytest.raises(SizingError, match="exceeds"):
        client.extract_structured("x" * 4096, _Result, budget=budget)
    assert not transport.requests
    with pytest.raises(SizingError, match="rejected"):
        client.extract_structured("bounded", _Result, budget=budget)
    assert len(transport.requests) == 1
