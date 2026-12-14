# Release manifest CLI contract

```text
archivatorium manifest merge RELEASE_ROOT SOURCE_MANIFEST [SOURCE_MANIFEST ...]
archivatorium manifest verify RELEASE_ROOT
```

## Merge

`RELEASE_ROOT` is an existing directory containing the Markdown and assets selected for release. Pass the stage and job manifests as explicit file paths. Supply completed stage manifests and finish all Markdown writes before assembly. Keep source manifest copies outside the release root and omit transient and lock files when packaging a working vault.

Merge includes an existing `RELEASE_ROOT/manifest.jsonl` automatically, which allows collection in a finished interlink vault. Validate all source files and the existing root before publication. Keep the existing root's entries and order. Append each additional distinct entry in source argument order and line order. Copied entries with the same ID and equal parsed content merge into one irrespective of JSON whitespace and object-key order. Arrays remain order-sensitive. Independent entries with the same ID and different content are conflicts. Include unreferenced invocation entries as well.

Merge recursively checks the packaged Markdown against the candidate entry set and reports any additional `manifest.jsonl` inside the release tree. A successful merge publishes the single root manifest atomically. On validation failure, leave the prior root manifest intact or absent if it did not exist. Source manifests remain untouched. Repeating a merge of the same inputs preserves the existing root.

## Verify

Verify a packaged release using only its Markdown files and root manifest. Check that the root is the only `manifest.jsonl` in the release tree, that every root ID occurs on exactly one line, and that every document reference resolves. An identical duplicate line in an already published root is invalid. A Markdown record without the field passes as legacy input. Validate present fields and surface malformed provenance, such as a scalar reference or malformed YAML containing the reserved field.

## Exit status and diagnostics

| Exit | Meaning |
| --- | --- |
| `0` | Merge published or already current, or standalone verification passed. |
| `1` | Data validation or I/O failed. |
| `2` | Click usage error. |

Print a short count summary on success. Report validation failures on stderr, aggregating findings when the inputs can be read.

- Missing reference. Include its ID and all affected release-relative Markdown paths.
- Conflict or duplicate root ID. Include its ID, all manifest locations as path and 1-based line, and all affected release-relative Markdown paths. Report an unreferenced conflict with its source locations.
- Invalid input. Include the manifest path and line for a malformed entry, or the release-relative path for invalid lineage. Diagnostics omit raw manifest records and credentials.
