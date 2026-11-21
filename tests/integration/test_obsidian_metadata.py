from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from archivatorium.cli import cli
from archivatorium.data_model import TAG_PREFIX_ENTITY
from archivatorium.models.metadata import AggregatedTaggingResult, MetadataSchema
from archivatorium.services.tagging_service import TaggingQualityError
from archivatorium.utils.metadata import parse_frontmatter


def create_mock_ollama_response(content: str) -> dict[str, dict[str, str]]:
    return {"message": {"role": "assistant", "content": content}}


@patch("ollama.Client.chat")
def test_obsidian_metadata_standard(
    mock_chat: Any, tmp_path: Path, hierarchy_file: Path, useful_tags_file: Path
) -> None:
    input_dir = tmp_path / "input"
    input_dir.mkdir()
    output_dir = tmp_path / "output"
    output_dir.mkdir()

    input_file = input_dir / "test.md"
    input_file.write_text("Test content", encoding="utf-8")

    mock_metadata = {
        "title": "Document Title",
        "summary": "Concise summary.",
        "abstract": "Detailed abstract.",
        "author_name": "John Doe",
        "date": "2026-01-01",
    }

    mock_chat.return_value = create_mock_ollama_response(
        MetadataSchema(**mock_metadata).model_dump_json()
    )

    runner = CliRunner()
    with patch("archivatorium.services.tagging_service.TaggingService.extract_tags"):
        result = runner.invoke(
            cli,
            [
                "metadata",
                str(input_dir),
                str(output_dir),
                "--hierarchy-file",
                str(hierarchy_file),
                "--tags-file",
                str(useful_tags_file),
            ],
        )
    assert result.exit_code == 0

    output_file = output_dir / "test.md"
    assert output_file.exists()
    content = output_file.read_text()

    metadata, body = parse_frontmatter(content)

    assert metadata["title"] == "Document Title"
    assert metadata["summary"] == "Concise summary."
    assert "abstract" not in metadata
    assert metadata["author_name"] == "John Doe"
    assert metadata["date"] == "2026-01-01"

    assert "> [!abstract]" in body
    assert "# Document Title" in body
    assert "Detailed abstract." in body


def test_obsidian_metadata_entities(
    tmp_path: Path, hierarchy_file: Path, useful_tags_file: Path
) -> None:
    input_dir = tmp_path / "input"
    input_dir.mkdir()
    output_dir = tmp_path / "output"
    output_dir.mkdir()

    input_file = input_dir / "test.md"
    input_file.write_text("Test content", encoding="utf-8")

    mock_metadata = {
        "title": "Entity Test",
        "date": "2026-01-01",
    }

    mock_tagging_result = AggregatedTaggingResult(
        conceptual_tags=[],
        entity_tags=[
            "State/United-Kingdom",
            "State/United-States",
            "Org/NATO",
            "City/United-Kingdom/London",
            "City/United-States/Washington",
        ],
        topic_tags=[],
    )

    runner = CliRunner()
    with (
        patch("ollama.Client.chat") as mock_chat,
        patch("archivatorium.services.tagging_service.TaggingService.extract_tags") as mock_extract,
    ):
        mock_chat.return_value = create_mock_ollama_response(
            MetadataSchema(**mock_metadata).model_dump_json()
        )
        mock_extract.return_value = mock_tagging_result

        result = runner.invoke(
            cli,
            [
                "metadata",
                str(input_dir),
                str(output_dir),
                "--hierarchy-file",
                str(hierarchy_file),
                "--tags-file",
                str(useful_tags_file),
            ],
        )
        assert result.exit_code == 0

        output_file = output_dir / "test.md"
        content = output_file.read_text()
        metadata, body = parse_frontmatter(content)

        # Excluded from frontmatter
        assert "mentioned_states" not in metadata
        assert "mentioned_organisations" not in metadata
        assert "mentioned_cities" not in metadata

        # Present in body callout
        assert "## Entities" in body
        assert "* States" in body
        assert f"  - #{TAG_PREFIX_ENTITY}/State/United-Kingdom" in body
        assert f"  - #{TAG_PREFIX_ENTITY}/State/United-States" in body
        assert "* Organisations" in body
        assert f"  - #{TAG_PREFIX_ENTITY}/Org/NATO" in body
        assert "* Cities" in body
        assert f"  - #{TAG_PREFIX_ENTITY}/City/United-Kingdom/London" in body
        assert f"  - #{TAG_PREFIX_ENTITY}/City/United-States/Washington" in body


@patch("ollama.Client.chat")
def test_substantive_output_includes_tags_section(
    mock_chat: Any, tmp_path: Path, hierarchy_file: Path, useful_tags_file: Path
) -> None:
    input_dir = tmp_path / "input"
    input_dir.mkdir()
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    (input_dir / "test.md").write_text("NATO nuclear planning consultation procedures")

    mock_chat.return_value = create_mock_ollama_response(
        MetadataSchema(title="Document", summary="Summary.").model_dump_json()
    )
    tagging_result = AggregatedTaggingResult(
        conceptual_tags=[
            "Nuclear-Planning",
            "Consultation-Procedures",
            "Nuclear-Release",
        ],
        entity_tags=["Org/NATO"],
        topic_tags=[],
    )

    runner = CliRunner()
    with patch(
        "archivatorium.services.tagging_service.TaggingService.extract_tags",
        return_value=tagging_result,
    ):
        result = runner.invoke(
            cli,
            [
                "metadata",
                str(input_dir),
                str(output_dir),
                "--hierarchy-file",
                str(hierarchy_file),
                "--tags-file",
                str(useful_tags_file),
            ],
        )

    assert result.exit_code == 0
    body = parse_frontmatter((output_dir / "test.md").read_text())[1]
    assert "## Tags" in body
    assert body.count("#Tags/") >= 3


@pytest.mark.parametrize("recover", [True, False])
@patch("ollama.Client.chat")
def test_metadata_retries_failed_documents_without_repeating_completed_stages(
    mock_chat: Any, tmp_path: Path, hierarchy_file: Path, useful_tags_file: Path, recover: bool
) -> None:
    input_dir = tmp_path / "input"
    input_dir.mkdir()
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    (input_dir / "test.md").write_text("NATO nuclear planning consultation procedures")

    mock_chat.return_value = create_mock_ollama_response(
        MetadataSchema(title="Document", summary="Summary.").model_dump_json()
    )

    runner = CliRunner()
    failure = TaggingQualityError("quality failure")
    replace = Path.replace

    def replace_output(source: Path, target: Path) -> Path:
        if target == output_dir / "test.md" and write_output.call_count == 1:
            raise OSError("temporary write failure")
        return replace(source, target)

    with (
        patch(
            "archivatorium.services.tagging_service.TaggingService.extract_tags",
            side_effect=(
                [failure, AggregatedTaggingResult(conceptual_tags=["Nuclear-Planning"])]
                if recover
                else failure
            ),
        ) as tagging,
        patch("archivatorium.processor_metadata.time.sleep"),
        patch.object(Path, "replace", autospec=True, side_effect=replace_output) as write_output,
    ):
        result = runner.invoke(
            cli,
            [
                "metadata",
                str(input_dir),
                str(output_dir),
                "--hierarchy-file",
                str(hierarchy_file),
                "--tags-file",
                str(useful_tags_file),
            ],
        )

    assert result.exit_code == 0
    mock_chat.assert_called_once()
    assert tagging.call_count == (2 if recover else 5)
    assert write_output.call_count == (2 if recover else 0)
    if recover:
        assert "#Tags/Nuclear-Planning" in (output_dir / "test.md").read_text()
    else:
        assert not (output_dir / "test.md").exists()
