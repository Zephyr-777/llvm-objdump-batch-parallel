#!/usr/bin/env bash
set -euo pipefail
if (( $# < 2 )); then
  printf 'Usage: bash %s BUILD_DIR NEW_OUTPUT_DIR [benchmark options]\n' "$0" >&2
  exit 2
fi
here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
build=$1
output=$2
shift 2
python=${PYTHON:-python3}
"$python" -B "$here/benchmark.py" --build-dir "$build" --output "$output" "$@"
"$python" -B "$here/summarize.py" "$output"
"$python" -B "$here/profile_layout.py" --build-dir "$build" --run "$output"
