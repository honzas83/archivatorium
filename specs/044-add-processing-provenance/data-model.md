# Data Model — Auditable Processing Provenance

## Command entry

One immutable object per line in UTF-8 `manifest.jsonl`. IDs identify invocations independently of filename, execution arguments, or model.

| Field | Type | Meaning and validation |
| --- | --- | --- |
| `schema_version` | Integer | Version 1 for the initial format. |
| `command_id` | String | Exactly 12 lowercase hexadecimal characters. Unique in a manifest. |
| `stage` | Enum | `ocr`, `clean`, `metadata`, or `interlink`. |
| `started_at` | String | UTC timestamp with explicit UTC offset or `Z`. |
| `arguments` | Object | Explicitly supplied public argument values under canonical parameter names. Sensitive values use a redaction marker. |
| `command` | String, optional in older entries | Shell-quoted launcher and arguments in their original order, with sensitive values redacted. |
| `software_revision` | Object | `kind` and `value`, using a Git commit or deterministic SHA-256 application-source fingerprint. |
| `inputs`, `outputs` | Named location objects | Stage input and output roots plus applicable auxiliary locations. Identifiers may describe a path or a snapshot. |
| `settings` | Object | Stage-specific effective values and applicable resolved defaults. |
| `model` | Object or null | Model-backed stages carry provider, requested model ID, served model ID if known, and identity source. Non-model stages use null. |
| `config_files` | List | Role, safe file location, and lowercase SHA-256 digest for each output-affecting configuration file used. |

A provider-facing model ID identifies the served model name, which can differ from the selected request name. When the provider omits identity from the response, record the request name as the provider-facing fallback and mark that evidence explicitly. A no-response invocation has a null served ID. No credential material, prompt or response body, or raw environment appears in the entry.

An entry can be referenced by zero or many records. Stages can complete or fail after entry publication without editing it. The entry represents invocation facts. The document write represents contribution.

## Document lineage

`manifest_ref` is a pipeline-owned YAML sequence of command ID strings in contribution order. A valid sequence has no duplicate IDs. Absence is valid for a legacy or unchanged record. Preserve existing known IDs from the retained input and append the current ID only on contribution. The field belongs to frontmatter and is excluded from extraction, tags, citations, and metadata callouts.

| Transition | Result |
| --- | --- |
| Fresh OCR content | Current OCR ID. |
| Resume keeping recognized pages and saving additional content | Prior retained IDs followed by current OCR ID. |
| Full OCR regeneration | Lineage of any actually retained input content, then current OCR ID. Typically current OCR ID alone. |
| Clean changes retained input Markdown | Input IDs followed by current clean ID. |
| Metadata writes an enriched record | Selected input IDs followed by current metadata ID. |
| Interlink changes a record | Existing record IDs followed by current interlink ID. |
| Skip, unchanged interlink, or dry run | Existing field stays as it was. |

## Release and verification findings

A release contains one root manifest and zero or more records. An entry from separate source manifests has one or more occurrences identified by manifest path and 1-based line. During merge, equal parsed entries with the same ID form one entry. Different entries with the same ID form a conflict. The release manifest itself must contain a single physical entry per ID.

A verification finding carries an issue type, the ID when available, the release-relative paths of all affected records, and the relevant manifest paths and line numbers. Missing-reference findings need no manifest occurrence. Unreferenced conflicts have an empty affected-record list. Malformed provenance is distinguished from absent provenance.
