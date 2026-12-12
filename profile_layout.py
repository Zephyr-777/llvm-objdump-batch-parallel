#!/usr/bin/env python3
"""Measure report bytes per file and per fixed 8-file chunk, outside timed runs."""

import argparse
import collections
import csv
import json
import mmap
import os
from pathlib import Path
import re
import sys
import tempfile

from benchmark import fingerprint, run_batch
from summarize import load_run


def profile(build, output_dir):
    config, groups = load_run(output_dir)
    if fingerprint(build / "bin" / "llvm-objdump") != config["objdump_sha256"]:
        raise ValueError("tool does not match run bundle")
    inputs = json.loads((output_dir / "inputs.json").read_text(encoding="utf-8"))
    temp_dir = output_dir / "logs"
    temp_dir.mkdir(exist_ok=True)
    rows = []
    chunk_rows = []
    for name, entries in inputs.items():
        paths = [item["path"] for item in entries]
        with tempfile.TemporaryDirectory(prefix="layout-", dir=output_dir) as tmp:
            report = Path(tmp) / "report.txt"
            with report.open("wb") as out:
                for offset in range(0, len(paths), 8):
                    run_batch(build / "bin" / "llvm-objdump", build, paths[offset:offset + 8], out,
                              config["timeout_per_invocation_s"], temp_dir / f"layout-{name}-{offset:04d}.stderr")
            if fingerprint(report) != groups[name][1, "baseline"]["sha256"]:
                raise ValueError(f"{name}: report differs from timed run")
            with report.open("rb") as source, mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ) as data:
                headers = list(re.finditer(rb"(?m)^(\./lib/[^\n]+):\tfile format [^\n]+\n", data))
                if [m[1] for m in headers] != [os.fsencode(p) for p in paths]:
                    raise ValueError(f"{name}: headers not in exact input order")
                boundaries = [0] + [match.start() for match in headers[1:]] + [len(data)]
            total_by_chunk = collections.defaultdict(int)
            for i, entry in enumerate(entries):
                size = boundaries[i + 1] - boundaries[i]
                chunk = i // 8 + 1
                rows.append((name, i + 1, chunk, entry["path"], entry["bytes"], size))
                total_by_chunk[chunk] += size
            chunk_rows.extend((name, i, value) for i, value in total_by_chunk.items())
    for filename, header, data in (
        ("layout-files.csv", ["workload", "index", "chunk", "path", "input_bytes", "output_bytes"], rows),
        ("layout-chunks.csv", ["workload", "chunk", "output_bytes"], chunk_rows),
    ):
        with (output_dir / filename).open("w", newline="", encoding="utf-8") as stream:
            writer = csv.writer(stream)
            writer.writerow(header)
            writer.writerows(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build-dir", required=True, type=Path)
    parser.add_argument("--run", required=True, type=Path)
    args = parser.parse_args()
    try:
        profile(args.build_dir.resolve(strict=True), args.run.resolve(strict=True))
    except (OSError, RuntimeError, ValueError, KeyError) as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
