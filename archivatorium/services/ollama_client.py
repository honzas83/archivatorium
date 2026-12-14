"""Native Ollama transport and backward-compatible structured facade."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any, TypeVar

from ollama import Client
from pydantic import BaseModel

from archivatorium.services.llm_budget import (
    ContextLimits,
    SizingError,
    context_rejected,
    positive_int,
)
from archivatorium.services.llm_client import (
    DEFAULT_MAX_ATTEMPTS,
    CompletionState,
    LLMClient,
    LLMError,
    LLMErrorCategory,
    ModelRequest,
    ModelResponse,
)

T = TypeVar("T", bound=BaseModel)

OLLAMA_TIMEOUT = 300.0
OLLAMA_STRUCTURED_OUTPUT_TOKENS = 2048


def _field(response: Any, key: str, default: Any = None) -> Any:
    return (
        response.get(key, default)
        if isinstance(response, Mapping)
        else getattr(response, key, default)
    )


def _model_name(name: str) -> str:
    return name if ":" in name.rsplit("/", 1)[-1] else f"{name}:latest"


def _model_system(details: Any) -> str:
    if system := _field(details, "system"):
        return str(system)
    # The SDK's ShowResponse does not expose the API's system field in every release.
    modelfile = _field(details, "modelfile") or ""
    match = re.search(r'^SYSTEM[ \t]+(?:"""([\s\S]*?)"""|([^\r\n]*))', modelfile, re.MULTILINE)
    if match is None:
        return ""
    return str(match[1] or match[2] or "")


class OllamaTransport:
    """Translate shared requests to the established native Ollama chat API."""

    provider = "ollama"

    def __init__(self, client: Any) -> None:
        self.client = client

    def _running_context(self, model: str) -> int | None:
        models = _field(self.client.ps(), "models") or ()
        for entry in models:
            name = _field(entry, "model") or _field(entry, "name")
            if isinstance(name, str) and _model_name(name) == _model_name(model):
                return positive_int(_field(entry, "context_length"))
        return None

    def metadata_context(self, model: str) -> ContextLimits:
        try:
            details = self.client.show(model)
            parameters = _field(details, "parameters") or ""
            configured = re.findall(r"^num_ctx[ \t]+([1-9][0-9]*)[ \t]*$", parameters, re.MULTILINE)
            running = self._running_context(model)
            if running is None:
                self.client.generate(model=model, stream=False)
                running = self._running_context(model)
        except Exception:  # noqa: BLE001 - prevent provider bodies from leaking through discovery
            raise SizingError("Could not verify the Ollama model context") from None

        metadata = _field(details, "model_info") or _field(details, "modelinfo") or {}
        if running is None and not configured:
            raise SizingError("Ollama model context is unknown; configure its context length")
        architecture = metadata.get("general.architecture")
        ceiling = positive_int(metadata.get(f"{architecture}.context_length"))
        total = min(
            value
            for value in (running, ceiling, *(int(item) for item in configured))
            if value is not None
        )
        template_bytes = len((_field(details, "template") or "").encode("utf-8"))
        system = _model_system(details)
        framing = 128 + template_bytes + len(system.encode("utf-8")) + 2 * system.count(" ")
        return ContextLimits(
            total,
            OLLAMA_STRUCTURED_OUTPUT_TOKENS,
            "gemma4" if architecture == "gemma4" else None,
            framing,
        )

    def generate(self, request: ModelRequest) -> ModelResponse:
        messages: list[dict[str, Any]] = []
        for message in request.messages:
            native_message: dict[str, Any] = {"role": message.role, "content": message.text}
            if message.images:
                native_message["images"] = [str(image) for image in message.images]
            messages.append(native_message)

        options: dict[str, int | float] = {}
        if request.options.context_tokens is not None:
            options["num_ctx"] = request.options.context_tokens
        for shared_name, native_name in (
            ("temperature", "temperature"),
            ("top_p", "top_p"),
            ("top_k", "top_k"),
            ("repeat_penalty", "repeat_penalty"),
            ("repeat_last_n", "repeat_last_n"),
            ("output_tokens", "num_predict"),
        ):
            value = getattr(request.options, shared_name)
            if value is not None:
                options[native_name] = value

        kwargs: dict[str, Any] = {"model": request.model, "messages": messages}
        if request.structured_result is not None:
            kwargs["format"] = request.structured_result.json_schema
        if options:
            kwargs["options"] = options
        if request.structured_result is None:
            kwargs["stream"] = False
        if request.reasoning.mode == "disabled":
            kwargs["think"] = False
        elif request.reasoning.mode == "effort":
            kwargs["think"] = request.reasoning.level

        budgeted = (
            request.structured_result is not None and request.options.context_tokens is not None
        )
        try:
            response = self.client.chat(**kwargs)
        except Exception as exc:
            if budgeted and context_rejected(exc):
                raise SizingError("Ollama rejected the request's model context") from None
            raise
        if budgeted and _field(response, "done_reason") == "length":
            raise LLMError(
                LLMErrorCategory.TRUNCATED,
                "Ollama exhausted the structured completion allowance",
                retryable=False,
            )
        if request.structured_result is not None:
            content = response["message"]["content"]
        else:
            content = getattr(response, "message", {}).get("content", "")
            if not content and isinstance(response, dict):
                content = response.get("message", {}).get("content", "")
        prompt_tokens = positive_int(_field(response, "prompt_eval_count")) if budgeted else None
        served = _field(response, "model")
        return ModelResponse(
            visible_text=content or "",
            finish_state=CompletionState.COMPLETE,
            usage={"prompt_tokens": prompt_tokens} if prompt_tokens is not None else None,
            served_model_id=served if isinstance(served, str) else None,
        )


class OllamaClient:
    """Historical structured-client API retained for existing callers."""

    response_observer: Callable[[str | None], None] | None = None

    def __init__(self, model: str = "gemma4:26b", host: str | None = None):
        self.model = model
        self.client = Client(host=host, timeout=OLLAMA_TIMEOUT)

    @property
    def provider(self) -> str:
        return "ollama"

    def metadata_context(self, model: str) -> ContextLimits:
        return OllamaTransport(self.client).metadata_context(model)

    def extract_structured(
        self,
        prompt: str,
        schema: type[T],
        retries: int = DEFAULT_MAX_ATTEMPTS - 1,
        model: str | None = None,
        **kwargs: Any,
    ) -> T:
        facade = LLMClient(OllamaTransport(self.client), self.model)
        facade.response_observer = self.response_observer
        return facade.extract_structured(
            prompt,
            schema,
            retries=retries,
            model=model,
            **kwargs,
        )
