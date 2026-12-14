import re
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from archivatorium.data_model import PageMetadata, ProcessingConfig
from archivatorium.processor import (
    FrequencyStore,
    filter_lines,
    format_blocks,
    is_filtered_line,
    load_filter_list,
    wrap_lines,
)
from archivatorium.services import provenance
from archivatorium.utils.docx_utils import create_docx_from_pages
from archivatorium.utils.files import (
    ensure_directory_exists,
    generate_frequency_report,
    get_filtered_path,
    get_output_path,
    scan_files,
    stage_assets,
)
from archivatorium.utils.logging import get_logger
from archivatorium.utils.metadata import (
    extract_page_number,
    read_lineage,
    split_frontmatter,
    stringify_frontmatter,
)


def analyze_page_metadata(
    lines: list[str], pdf_page_num: int, filter_list: set[frozenset[str]]
) -> PageMetadata:
    """Analyze a single page for markers and filtered metadata."""
    metadata = PageMetadata(pdf_page_number=pdf_page_num)

    # 1. Find all -X- markers
    marker_indices = []
    for idx, line in enumerate(lines):
        if extract_page_number(line) is not None:
            marker_indices.append(idx)

    if not marker_indices:
        metadata.body_lines = lines
        return metadata

    first_marker_idx = marker_indices[0]
    last_marker_idx = marker_indices[-1]

    metadata.original_page_number = extract_page_number(lines[first_marker_idx])

    # Nearness window
    window = 5

    to_remove = set(marker_indices)

    # If there's only one marker, decide if it's header or footer based on position
    is_only_one = len(marker_indices) == 1
    marker_is_header = True
    if is_only_one:
        # If marker is in the lower half of the page lines, treat it as footer anchor
        if first_marker_idx > len(lines) / 2:
            marker_is_header = False

    # 2. Check near first marker (Header)
    if not is_only_one or marker_is_header:
        search_start = max(0, first_marker_idx - window)
        search_end = min(len(lines), first_marker_idx + window + 1)
        for idx in range(search_start, search_end):
            if idx == first_marker_idx:
                continue
            if is_filtered_line(lines[idx], filter_list):
                # Check if it's closer to the first or last marker
                dist_first = abs(idx - first_marker_idx)
                dist_last = abs(idx - last_marker_idx)

                if not is_only_one:
                    if dist_first <= dist_last:
                        if idx < first_marker_idx:
                            metadata.header_left.append(lines[idx].strip())
                        else:
                            metadata.header_right.append(lines[idx].strip())
                        to_remove.add(idx)
                else:
                    if idx < first_marker_idx:
                        metadata.header_left.append(lines[idx].strip())
                    else:
                        metadata.header_right.append(lines[idx].strip())
                    to_remove.add(idx)

    # 3. Check near last marker (Footer)
    if not is_only_one or not marker_is_header:
        search_start = max(0, last_marker_idx - window)
        search_end = min(len(lines), last_marker_idx + window + 1)
        for idx in range(search_start, search_end):
            if idx == last_marker_idx or idx in to_remove:
                continue
            if is_filtered_line(lines[idx], filter_list):
                if idx < last_marker_idx:
                    metadata.footer_left.append(lines[idx].strip())
                else:
                    metadata.footer_right.append(lines[idx].strip())
                to_remove.add(idx)

    # 4. Filter remaining lines for body
    body_lines = []
    for idx, line in enumerate(lines):
        if idx in to_remove:
            continue
        # We still need to filter other lines that aren't metadata
        if is_filtered_line(line, filter_list):
            continue
        body_lines.append(line)

    metadata.body_lines = body_lines
    return metadata


def split_into_raw_pages(lines: list[str]) -> list[tuple[int, list[str]]]:
    """Split lines into raw blocks based on # Page N markers."""
    pages: list[tuple[int, list[str]]] = []
    current_page: list[str] = []
    current_pdf_num = 1

    for line in lines:
        trimmed = line.strip()
        match = re.match(r"^#\s*Page\s+(\d+)$", trimmed, re.IGNORECASE)
        if match or trimmed == "---":
            # Only append if there is actual content in the current page
            if any(line_ref.strip() for line_ref in current_page):
                pages.append((current_pdf_num, current_page))
            elif pages:
                # Special case: consecutive markers.
                # If we have content-less pages, the spec says to include them
                # but only if it's explicitly # Page N.
                # '---' followed by '# Page N' should probably be one page break.
                pass

            if match:
                current_pdf_num = int(match.group(1))
            else:
                current_pdf_num += 1

            current_page = []
            continue
        current_page.append(line)

    if any(line_ref.strip() for line_ref in current_page):
        pages.append((current_pdf_num, current_page))

    return pages


def run_processing(
    config: ProcessingConfig, invocation: provenance.Invocation | None = None
) -> None:
    """Coordinate the OCR post-processing."""
    logger = get_logger()

    # Load filter list
    filter_list = load_filter_list(config.filter_file_path, invocation)
    if filter_list:
        logger.info(f"Loaded {len(filter_list)} filter patterns from {config.filter_file_path}")
    else:
        logger.info("No filter file provided or file empty. Proceeding without filtering.")

    freq_store = FrequencyStore()
    files = sorted(scan_files(config.input_dir, config.input_mask))
    if not config.dry_run:
        stage_assets(config.input_dir, config.output_dir, skip=set(files))

    logger.info(f"Processing {len(files)} files...")

    for input_file in files:
        output_path = get_output_path(input_file, config.input_dir, config.output_dir)

        content = input_file.read_bytes().decode("utf-8")
        frontmatter, prefix, body = split_frontmatter(content)
        lines = StringIO(body, newline=None).readlines()

        # Phase A: Standard MD processing (for .md output)
        filtered_lines, dropped = filter_lines(lines, filter_list)

        for line in filtered_lines:
            freq_store.update(line, input_file)

        if not filtered_lines:
            cleaned = []
        else:
            blocks = wrap_lines(filtered_lines, config)
            cleaned = format_blocks(blocks)

        if not config.dry_run:
            cleaned_body = "\n".join(cleaned) + "\n"
            updated = prefix + cleaned_body
            if invocation is not None and cleaned_body != body:
                refs = read_lineage(content)
                frontmatter["manifest_ref"] = [*refs, invocation.persist()]
                updated = stringify_frontmatter(frontmatter) + cleaned_body
            if updated != content or output_path.resolve() != input_file.resolve():
                provenance.atomic_publish(output_path, updated.encode("utf-8"))
            logger.debug(f"Processed {input_file} -> {output_path}")

        if config.save_filtered and dropped:
            filtered_path = get_filtered_path(output_path)
            provenance.atomic_publish(filtered_path, ("\n".join(dropped) + "\n").encode("utf-8"))
            logger.debug(f"Saved filtered lines to {filtered_path}")

        # Phase B: Enhanced DOCX generation
        if config.docx_output_dir and not config.dry_run:
            docx_path = get_output_path(input_file, config.input_dir, config.docx_output_dir)
            docx_path = docx_path.with_suffix(".docx")
            ensure_directory_exists(docx_path)

            raw_pages = split_into_raw_pages(lines)
            processed_pages = []

            for pdf_num, page_lines in raw_pages:
                metadata = analyze_page_metadata(page_lines, pdf_num, filter_list)

                # Wrap body lines for DOCX specifically
                if metadata.body_lines:
                    blocks = wrap_lines(metadata.body_lines, config)
                    metadata.body_lines = format_blocks(blocks)

                processed_pages.append(metadata)

            with TemporaryDirectory(dir=docx_path.parent) as temp:
                staged_docx = Path(temp) / docx_path.name
                create_docx_from_pages(processed_pages, staged_docx)
                staged_docx.replace(docx_path)
            logger.debug(f"Generated DOCX with enhanced headers/footers: {docx_path}")

    # Pass 2: Generation of Frequency Report (AFTER all processing)
    logger.info("Generating consolidated frequency report...")
    report_path = config.frequency_file_path
    if not report_path.parents or report_path.parent == Path("."):
        report_path = config.output_dir / report_path

    generate_frequency_report(report_path, freq_store)
    logger.info(f"Frequency report saved to {report_path}")

    logger.info("Processing complete")
