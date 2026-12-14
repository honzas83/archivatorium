import pytest
from ollama import Client, ProcessResponse, ShowResponse


@pytest.fixture(autouse=True)
def mock_ollama_discovery(monkeypatch):
    """Provide deterministic metadata context for integration tests that mock native chat."""
    monkeypatch.setattr(
        Client,
        "show",
        lambda _client, _model: ShowResponse(
            model_info={"general.architecture": "gemma4", "gemma4.context_length": 131072},
            parameters="num_ctx 65536",
        ),
    )
    monkeypatch.setattr(Client, "ps", lambda _client: ProcessResponse(models=[]))
    monkeypatch.setattr(Client, "generate", lambda *_args, **_kwargs: None)
