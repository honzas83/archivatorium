import json
from unittest.mock import MagicMock, patch

import pytest
from pydantic import BaseModel

from archivatorium.services.ollama_client import OLLAMA_TIMEOUT, OllamaClient


class _Payload(BaseModel):
    value: str


def test_structured_client_preserves_native_constructor_and_complete_request() -> None:
    with patch("archivatorium.services.ollama_client.Client") as client_class:
        native = client_class.return_value
        native.chat.return_value = {"message": {"content": '{"value":"ok"}'}}
        client = OllamaClient(model="chosen", host=None)

        result = client.extract_structured("prompt", _Payload, think=False)

    assert result == _Payload(value="ok")
    client_class.assert_called_once_with(host=None, timeout=OLLAMA_TIMEOUT)
    native.chat.assert_called_once_with(
        model="chosen",
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a specialized metadata extraction assistant. "
                    "Extract requested fields accurately and respond "
                    "strictly in JSON format matching the schema."
                ),
            },
            {
                "role": "user",
                "content": (
                    "prompt\n\nStrictly follow this JSON schema:\n"
                    f"{json.dumps(_Payload.model_json_schema(), indent=2)}"
                ),
            },
        ],
        format=_Payload.model_json_schema(),
        options={"temperature": 0},
        think=False,
    )


def test_structured_validation_retry_accumulates_only_corrective_prompt() -> None:
    client = OllamaClient.__new__(OllamaClient)
    client.model = "chosen"
    client.client = MagicMock()
    client.client.chat.side_effect = [
        {"message": {"content": "[]"}},
        {"message": {"content": "{}"}},
        {"message": {"content": '{"value":"ok"}'}},
    ]

    result = client.extract_structured("prompt", _Payload, retries=2, think="high")

    assert result.value == "ok"
    calls = client.client.chat.call_args_list
    assert len(calls) == 3
    assert [call.kwargs["think"] for call in calls] == ["high", "high", "high"]
    assert [call.kwargs["model"] for call in calls] == ["chosen", "chosen", "chosen"]
    prompts = [call.kwargs["messages"][1]["content"] for call in calls]
    assert prompts[0].count("IMPORTANT: Previous response failed validation:") == 0
    assert prompts[1].count("IMPORTANT: Previous response failed validation:") == 1
    assert prompts[2].count("IMPORTANT: Previous response failed validation:") == 2


def test_non_validation_exception_uses_five_attempts() -> None:
    client = OllamaClient.__new__(OllamaClient)
    client.model = "chosen"
    client.client = MagicMock()
    client.client.chat.side_effect = RuntimeError("offline")

    with (
        patch("archivatorium.services.llm_client.time.sleep"),
        pytest.raises(RuntimeError, match="offline"),
    ):
        client.extract_structured("prompt", _Payload)

    assert client.client.chat.call_count == 5


def test_budgeted_ollama_capacity_uses_configured_and_running_limits():
    from unittest.mock import MagicMock

    from archivatorium.services.ollama_client import OllamaTransport

    native = MagicMock()
    native.show.return_value = {
        "model_info": {"general.architecture": "gemma4", "gemma4.context_length": 131072},
        "parameters": "temperature 0.1\nnum_ctx 45056",
        "template": "model template",
        "modelfile": 'LICENSE """' + "license" * 1000 + '"""\nSYSTEM """System configuration"""',
    }
    native.ps.return_value = {"models": [{"model": "gemma4:31b", "context_length": 49152}]}
    limits = OllamaTransport(native).metadata_context("gemma4:31b")
    assert limits.total == 45056
    assert limits.completion == 2048
    assert limits.tokenizer_family == "gemma4"
    assert limits.framing == 128 + len("model template") + len("System configuration") + 2
    native.generate.assert_not_called()
    native.show.return_value["parameters"] = ""
    native.ps.side_effect = [{"models": []}, native.ps.return_value]
    assert OllamaTransport(native).metadata_context("gemma4:31b").total == 49152
    native.generate.assert_called_once_with(model="gemma4:31b", stream=False)


def test_ollama_architecture_ceiling_alone_is_not_runtime_evidence():
    from unittest.mock import MagicMock

    import pytest

    from archivatorium.services.llm_budget import SizingError
    from archivatorium.services.ollama_client import OllamaTransport

    native = MagicMock()
    native.show.return_value = {
        "model_info": {"general.architecture": "gemma4", "gemma4.context_length": 131072}
    }
    native.ps.return_value = {"models": []}
    with pytest.raises(SizingError, match="Ollama.*context"):
        OllamaTransport(native).metadata_context("gemma4:31b")


def test_budgeted_native_context_rejection_is_terminal_and_sanitized():
    from unittest.mock import MagicMock

    import pytest
    from ollama import ResponseError

    from archivatorium.models.metadata import MetadataSchema
    from archivatorium.services.llm_budget import BudgetPolicy, ContextLimits, SizingError
    from archivatorium.services.llm_client import LLMClient, structured_budget
    from archivatorium.services.ollama_client import OllamaTransport

    native = MagicMock()
    native.chat.side_effect = ResponseError(
        "input exceeds context length: sample-private-body", 400
    )
    client = LLMClient(OllamaTransport(native), "gemma4:31b")
    policy = BudgetPolicy(lambda: ContextLimits(65_536, 2048), counter=len)
    budget = structured_budget(policy, "metadata", "", MetadataSchema)

    with pytest.raises(SizingError, match="Ollama rejected") as error:
        client.extract_structured("request", MetadataSchema, budget=budget)

    assert "sample-private-body" not in str(error.value)
    native.chat.assert_called_once()
