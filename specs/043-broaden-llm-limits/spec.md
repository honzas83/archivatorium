# Feature Specification: Broaden LLM Limits

**Feature Branch**: `codex/043-broaden-llm-limits`

**Created**: 2026-12-14

**Status**: Draft

**Input**: Set a 32,000-token document input limit for metadata extraction and tagging.

## Clarifications

### Session 2026-12-14

- Q: Which workflows should use the 32,000-token document input limit? → A: Metadata extraction and tagging.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Extract metadata from more of the document (Priority: P1)

An archivist processing a long document can use evidence that appears beyond the old character cutoff when extracting its title, date, summary, and other metadata.

**Why this priority**: Longer source coverage gives metadata extraction access to evidence it previously omitted.

**Independent Test**: Submit a document whose identifying evidence appears after character 10,000 and within the effective token allowance. Verify that the extracted metadata reflects that evidence.

**Acceptance Scenarios**:

1. Given a document within the effective allowance, when metadata is extracted, then the primary pass receives the full cleaned document in source order.
2. Given a document that exceeds the effective allowance, when metadata is extracted, then the primary pass receives the longest opening excerpt that fits and reports that it used an excerpt.
3. Given that the primary pass found no official date and omitted part of the document, when the date fallback runs, then it examines the end of the document within its own effective allowance and records the official date if found.

### User Story 2 - Tag the whole document (Priority: P1)

An archivist can tag a document in one pass when it fits the effective allowance and still obtain tags from across a longer document.

**Why this priority**: Evidence near the end of a long document can affect its tags.

**Independent Test**: Tag documents at 32,000 and 32,001 tokens with a model that can accommodate the full allowance. Verify that the first uses one request and the second uses bounded windows that cover the entire document.

**Acceptance Scenarios**:

1. Given a document within the effective allowance, when tagging runs, then it sends the full cleaned document in one request.
2. Given a document over the effective allowance, when tagging runs, then it processes overlapping windows in source order without gaps, and combines results using the existing tag aggregation rules.

### User Story 3 - Process documents within the selected model's capacity (Priority: P2)

An operator can process the same archive with models that have different context capacities and understand when model capacity reduces the document coverage.

**Why this priority**: Requests need enough room for both the source text and the response, especially in unattended batches.

**Independent Test**: Process the same oversized document with two models that have different usable context capacities. Verify the input allowance and reported coverage for each.

**Acceptance Scenarios**:

1. Given a model with enough capacity for 32,000 document tokens plus all request overhead and the response budget, when the document contains exactly 32,000 tokens, then the primary pass receives the full document.
2. Given a model with a smaller usable context, when a document exceeds the effective allowance, then each metadata or tagging request uses its own smaller allowance and diagnostics explain the reduction.
3. Given that available capacity cannot be established reliably or leaves no room for source text, when a metadata or tagging request cannot be sized safely, then the document receives a clear diagnostic identifying the limiting condition.

### Edge Cases

- A document ending exactly at the effective limit fits in one primary metadata request or one tagging request. A document one token over the limit uses a metadata opening excerpt and multiple tagging windows.
- The date fallback runs when the primary pass returned no date and omitted source text. A primary pass that received the complete document requires no second scan.
- If a date fallback cannot recover a date, the successful primary metadata remains available and the date stays unset.
- Multilingual text and OCR fragments can have different token counts at the same character length. Excerpts and windows must preserve readable text and source order.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: Metadata extraction and tagging MUST each accept up to 32,000 tokens of cleaned document text per request when the selected model can accommodate them.
- **FR-002**: Each metadata or tagging request MUST fit the selected model's usable context by budgeting for instructions, structured response requirements, any taxonomy or tag guidance sent with the request, document text, and the response, including reasoning tokens where applicable. When capacity is uncertain, the request MUST use a conservative allowance supported by the available information or report why it cannot be sized safely.
- **FR-003**: The primary pass MUST use the full cleaned document when it fits. Otherwise, it MUST use the longest opening excerpt within the effective allowance while preserving readable text and source order.
- **FR-004**: If the primary pass omits document text and finds no official date, a date-only pass MUST examine the longest ending excerpt that fits that request's effective allowance, capped at 32,000 document tokens. A failed or inconclusive date-only pass MUST preserve successful primary metadata.
- **FR-005**: Diagnostics MUST identify whether the workflow uses a full document, an excerpt, or multiple tagging windows and state when the selected model reduces the effective allowance below 32,000 document tokens. Diagnostics MUST omit source text and credentials.
- **FR-006**: Metadata extraction and tagging MUST retain their existing output formats and batch resume behavior.
- **FR-007**: Tagging MUST use one request if the full cleaned document fits its effective allowance. Otherwise, it MUST process the entire document in overlapping windows within the effective allowance for each request and combine the results using the existing tag validation and aggregation rules.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A model with sufficient capacity receives the full document in one primary metadata request and one tagging request at 31,999 and 32,000 document tokens. At 32,001 tokens, metadata receives a bounded opening excerpt and tagging receives multiple bounded windows with no gaps in source coverage.
- **SC-002**: In each controlled lower-capacity case, metadata and tagging requests fit the model's usable context, and diagnostics explain the reduced per-request allowance.
- **SC-003**: In controlled examples, metadata uses identifying evidence beyond character 10,000 when it lies within the primary excerpt, and the date fallback recovers an official date that appears only in the ending excerpt.
- **SC-004**: Boundary cases with different languages and OCR artifacts stay within the effective allowance and produce readable excerpts and windows.
- **SC-005**: In a controlled tagging example, approved tags supported only by the final window appear in the combined output, with duplicate tags across windows handled by the existing aggregation rules.

## Assumptions

- The 32,000-token limit applies to cleaned source text per request for both workflows. Instructions and the response budget consume additional model context.
- For oversized documents, metadata uses the opening excerpt and the ending-date fallback, and tagging covers the whole document across windows.
- OCR limits and changes to provider completion defaults are outside this feature.
