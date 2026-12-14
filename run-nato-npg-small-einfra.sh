#!/bin/sh
set -eu

if [ "$#" -gt 1 ]; then
    printf 'Usage: %s [path-to-e-infra-token-file]\n' "$0" >&2
    exit 2
fi

token_file=${1:-}
if [ -n "$token_file" ]; then
    case "$token_file" in
        /*) ;;
        *) token_file="$PWD/$token_file" ;;
    esac
    if [ ! -r "$token_file" ]; then
        printf 'Cannot read the e-INFRA token file: %s\n' "$token_file" >&2
        exit 2
    fi
elif [ -z "${E_INFRA_API_TOKEN:-}" ]; then
    printf 'Set E_INFRA_API_TOKEN or pass the path to your protected token file.\n' >&2
    exit 2
fi

repo_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
cd "$repo_dir"
export PATH="$repo_dir/.venv/bin:$PATH"
source_dir="$repo_dir/NATO_NPG_small"
run_dir="$repo_dir/data/NATO_NPG_small_einfra"
ocr_dir="$run_dir/NATO_NPG_small_ocr"
clean_dir="$run_dir/NATO_NPG_small_clean"
metadata_dir="$run_dir/NATO_NPG_small_metadata"
release_dir="$run_dir/NATO_NPG_small_release"

if [ ! -x "$repo_dir/.venv/bin/python3" ] || [ ! -d "$source_dir" ]; then
    printf 'Expected the project virtual environment and NATO_NPG_small in %s.\n' "$repo_dir" >&2
    exit 2
fi
set -- --llm-provider e-infra --model qwen3.8-27b --model-think medium
if [ -n "$token_file" ]; then
    set -- "$@" --llm-api-key-file "$token_file"
fi

printf '\nOCR with e-INFRA\n'
./archivatorium.py ocr "$source_dir" "$ocr_dir" "$@" --mode qwen38 --concurrency 4

printf '\nClean OCR Markdown\n'
./archivatorium.py clean "$ocr_dir" "$clean_dir"

printf '\nExtract metadata with e-INFRA\n'
./archivatorium.py metadata "$clean_dir" "$metadata_dir" "$@" \
    --concurrency 4 --overwrite \
    --hierarchy-file topics/NATO_themes_v2.yaml \
    --tags-file topics/USEFUL_TAGS.yaml

printf '\nBuild the release\n'
./archivatorium.py interlink "$metadata_dir" "$release_dir"
printf '\nRelease written to %s\n' "$release_dir"
