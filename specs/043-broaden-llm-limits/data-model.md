# Data Model: Broaden LLM Limits

All budget state is in memory for one command invocation.

| Entity | Fields | Relationships and rules |
|---|---|---|
| Model context | Provider, endpoint identity, model ID, total context, optional maximum completion, evidence source | Cache once per endpoint/model during eligible inference. Values are positive integers. Trust deployment evidence over model architecture. Keep credentials out of evidence and diagnostics. |
| Source counter | Counting mode, local tokenizer identity or verified conservative policy | Shared by document measurement, source selection, and request rechecks. Exact mode uses the deployed tokenizer. Conservative mode never relies on a words-per-token ratio. Keep matching and framing assumptions specific to the provider/model. |
| Pass budget | Pass kind, context total, fixed request cost, completion allowance, effective source allowance | One budget per actual primary, date-only, or tagging prompt recipe. The effective allowance is at most 32,000 and at most total context minus overhead and completion. Count the assembled request again before sending, including schema and retry text. The completion allowance matches the limit sent to the provider. |
| Source range | Start and exclusive end as Unicode character offsets into cleaned source, measured size, coverage type | Preserve original text and order. The primary range starts at zero. The date range ends at the document end. Tagging windows collectively cover the entire source, overlap where capacity permits, and always advance. A candidate with changed tokenization at its boundaries is rechecked as its own substring. |
| Sizing failure | Pass kind, reason, safe numeric limits when available | Report unknown model capacity, unverified counting policy, insufficient remaining context, or a provider-confirmed context rejection. Use a typed terminal result that is distinct from a tagging-quality error or output exhaustion. |

## State transitions

1. Eligible document → context resolved → pass budget calculated → whole-document request, excerpt, or tagging windows.
2. Primary succeeds with omitted source and no date → independently size and run one date extraction. Failure or no recovered date keeps the primary metadata.
3. Tag window succeeds → collect tags → validate and aggregate after the complete source has been covered. A terminal sizing failure follows the existing per-document failure path.
4. Model context unavailable or no complete source character fits → report a sizing failure before transmitting the affected source request. Explicit context rejection also ends that sizing path; it does not replay the same payload.
