# Feature Specification: Broaden LLM Limits

**Feature Branch**: `codex/043-broaden-llm-limits`

**Created**: 2026-12-14

**Status**: Draft

**Input**: Broaden document metadata extraction from 10,000 characters to 32k tokens and review similar hardcoded LLM limits.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Extract metadata from more of the document (Priority: P1)

An archivist processing a long document can use evidence that appears beyond the old character cutoff when extracting its title, date, summary, and other metadata.

**Why this priority**: Longer source coverage gives metadata extraction access to evidence it previously omitted.

**Independent Test**: Submit a document whose identifying evidence appears after character 10,000 and within the effective token allowance. Verify that the extracted metadata reflects that evidence.

**Acceptance Scenarios**:

1. Given a document within the effective allowance, when metadata is extracted, then the primary pass receives the full cleaned document in source order.
2. Given a document that exceeds the effective allowance, when metadata is extracted, then the primary pass receives the longest opening excerpt that fits and reports that it used an excerpt.
3. Given that the primary pass found no official date and omitted part of the document, when the date fallback runs, then it examines the end of the document within its own effective allowance and records the official date if found.

### User Story 2 - Process documents within the selected model's capacity (Priority: P2)

An operator can process the same archive with models that have different context capacities and understand when model capacity reduces the document coverage.

**Why this priority**: Requests need enough room for both the source text and the response, especially in unattended batches.

**Independent Test**: Process the same oversized document with two models that have different usable context capacities. Verify the input allowance and reported coverage for each.

**Acceptance Scenarios**:

1. Given a model with enough capacity for 32,000 document tokens plus all request overhead and the response budget, when the document contains exactly 32,000 tokens, then the primary pass receives the full document.
2. Given a model with a smaller usable context, when a document would exceed that context, then the primary and date passes each use a smaller allowance and diagnostics explain the reduction.
3. Given that available capacity cannot be established reliably or leaves no room for source text, when metadata extraction cannot be sized safely, then the document receives a clear diagnostic identifying the limiting condition.

### Edge Cases

- A document ending exactly at the effective limit is fully covered. A document one token over the limit uses an opening excerpt.
- The date fallback runs when the primary pass returned no date and omitted source text. A primary pass that received the complete document requires no second scan.
- If a date fallback cannot recover a date, the successful primary metadata remains available and the date stays unset.
- Multilingual text and OCR fragments can have different token counts at the same character length. Excerpts must preserve readable text and source order.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The primary metadata pass MUST accept up to 32,000 tokens of cleaned document text per request when the selected model can accommodate them.
- **FR-002**: Each metadata request MUST fit the selected model's usable context by budgeting for request instructions, structured response requirements, document text, and the response, including reasoning tokens where applicable. When capacity is uncertain, the request MUST use a conservative allowance supported by the available information or report why it cannot be sized safely.
- **FR-003**: The primary pass MUST use the full cleaned document when it fits. Otherwise, it MUST use the longest opening excerpt within the effective allowance while preserving readable text and source order.
- **FR-004**: If the primary pass omits document text and finds no official date, a date-only pass MUST examine the longest ending excerpt that fits that request's effective allowance, capped at 32,000 document tokens. A failed or inconclusive date-only pass MUST preserve successful primary metadata.
- **FR-005**: Diagnostics MUST distinguish full-document processing from excerpt processing and state when the selected model reduces the effective allowance below 32,000 document tokens. Diagnostics MUST omit source text and credentials.
- **FR-006**: Metadata MUST retain its existing output fields, output format, and batch resume behavior.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A supported model with sufficient capacity receives the full document in each acceptance case at 31,999 and 32,000 document tokens. It receives a bounded opening excerpt at 32,001 tokens.
- **SC-002**: In each controlled lower-capacity case, the metadata request fits the model's usable context, and the operator can tell from diagnostics why document coverage was reduced.
- **SC-003**: In controlled examples, metadata uses identifying evidence beyond character 10,000 when it lies within the primary excerpt, and the date fallback recovers an official date that appears only in the ending excerpt.
- **SC-004**: Boundary cases with different languages and OCR artifacts stay within the same token allowance and produce readable excerpts.

## Assumptions

- 32k means 32,000 tokens of cleaned source text per metadata request. Instructions and the response budget consume additional model context.
- The metadata workflow keeps its opening-excerpt and ending-date strategy for oversized documents. Whole-document extraction across multiple calls is outside this feature.
- Changes to tagging budgets, OCR profiles, and provider completion defaults are follow-up candidates from the audit. The 32,000-token input target applies to document metadata.
