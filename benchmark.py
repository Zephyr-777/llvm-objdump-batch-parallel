#!/usr/bin/env python3
"""End-to-end llvm-objdump batching/multicore experiment (macOS/Linux)."""

import argparse
import concurrent.futures
import csv
import datetime
import hashlib
import itertools
import json
import os
from pathlib import Path
import platform
import random
import re
import resource
import shutil
import subprocess
import sys
import tempfile
import time


WORKLOADS = {
    "support": "lib/Support/CMakeFiles/LLVMSupport.dir",
    "aarch64": "lib/Target/AArch64/CMakeFiles/LLVMAArch64CodeGen.dir",
}
FLAGS = ("--no-debuginfod", "--disassembler-color=off", "-d")
CASES = {
    "baseline": (1, 1, False),
    "batch": (8, 1, False),
    "parallel": (1, 4, False),
    "combined": (8, 4, False),
    "direct": (1, 1, True),
    "batch-j2": (8, 2, False),
    "batch-j8": (8, 8, False),
}
FIELDS = (
    "workload", "phase", "block", "order", "case", "batch_size", "workers",
    "files", "input_bytes", "launches", "wall_s", "child_user_s",
    "child_system_s", "driver_cpu_s", "output_bytes", "sha256", "status", "message",
)


def fingerprint(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inventory(root, subdir, limit=None):
    files = sorted((root / subdir).rglob("*.o"))
    if not files:
        raise ValueError(f"no object files in {root / subdir}")
    return [
        {"path": "./" + p.relative_to(root).as_posix(),
         "bytes": p.stat().st_size, "sha256": fingerprint(p)}
        for p in files[:limit]
    ]


def chunks(items, size):
    return [items[i:i + size] for i in range(0, len(items), size)]


def run_batch(binary, root, inputs, sink, timeout, log):
    result = subprocess.run(
        [str(binary), *FLAGS, *inputs], cwd=root, stdout=sink,
        stderr=subprocess.PIPE, timeout=timeout, check=False,
    )
    if result.stderr or result.returncode:
        log.write_bytes(result.stderr)
    if result.returncode:
        raise RuntimeError(f"llvm-objdump exit {result.returncode} for {inputs[0]} (see {log.name})")


def run_spooled(binary, root, jobs, workers, timeout, scratch, output, logs):
    def process(job):
        index, inputs = job
        part = scratch / f"{index:04d}.part"
        with part.open("wb") as sink:
            run_batch(binary, root, inputs, sink, timeout, logs / f"{index:04d}.stderr")
        return part

    indexed = list(enumerate(jobs))
    if workers == 1:
        pieces = list(map(process, indexed))
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(process, job) for job in indexed]
            try:
                # Observe failures in completion order, but merge in input order.
                for future in concurrent.futures.as_completed(futures):
                    future.result()
            except BaseException:
                for future in futures:
                    future.cancel()
                raise
            pieces = [future.result() for future in futures]
    with output.open("wb") as sink:
        for piece in pieces:
            with piece.open("rb") as source:
                shutil.copyfileobj(source, sink, 1 << 20)


def timed_report(binary, root, files, case, timeout, scratch, output, logs):
    batch, workers, direct = CASES[case]
    jobs = chunks(files, batch)
    c0 = resource.getrusage(resource.RUSAGE_CHILDREN)
    p0 = time.process_time()
    t0 = time.perf_counter()
    if direct:
        with output.open("wb") as sink:
            for i, inputs in enumerate(jobs):
                run_batch(binary, root, inputs, sink, timeout, logs / f"{i:04d}.stderr")
    else:
        run_spooled(binary, root, jobs, workers, timeout, scratch, output, logs)
    wall = time.perf_counter() - t0
    p1 = time.process_time()
    c1 = resource.getrusage(resource.RUSAGE_CHILDREN)
    return {"launches": len(jobs), "wall_s": wall,
            "child_user_s": c1.ru_utime - c0.ru_utime,
            "child_system_s": c1.ru_stime - c0.ru_stime,
            "driver_cpu_s": p1 - p0}


def verify_headers(output, files):
    prefix = os.fsencode("./lib/")
    marker = b":\tfile format "
    with output.open("rb") as stream:
        actual = [line.split(marker, 1)[0] for line in stream
                  if line.startswith(prefix) and marker in line]
    expected = [os.fsencode(name) for name in files]
    if actual != expected:
        raise ValueError(f"object headers out of order or incomplete: {len(actual)} vs {len(expected)}")


def equal_bytes(a, b):
    with a.open("rb") as left, b.open("rb") as right:
        while True:
            x = left.read(1 << 20)
            y = right.read(1 << 20)
            if x != y:
                return False
            if not x:
                return True


def write_json(path, record):
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def command_info(command, cwd=None):
    try:
        p = subprocess.run(command, cwd=cwd, text=True, capture_output=True, timeout=15)
        return p.stdout.strip() if p.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def environment(root, binary, args):
    cache = root / "CMakeCache.txt"
    keys = re.compile(r"^(CMAKE_(BUILD_TYPE|GENERATOR|CXX_COMPILER|M(AKE_PROGRAM|INIMUM_REQUIRED_VERSION)|OSX_ARCHITECTURES)|LLVM_(TARGETS_TO_BUILD|ENABLE_(PROJECTS|ASSERTIONS|LTO)|BUILD_LLVM_DYLIB)):" )
    config = [line for line in cache.read_text(errors="replace").splitlines() if keys.match(line)] if cache.is_file() else []
    return {
        "utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "platform": platform.platform(), "python": platform.python_version(),
        "cpu_count": os.cpu_count(), "build_root": str(root),
        "cpu": command_info(["sysctl", "-n", "machdep.cpu.brand_string"]),
        "memory_bytes": command_info(["sysctl", "-n", "hw.memsize"]),
        "power": command_info(["pmset", "-g", "batt"]),
        "os_version": command_info(["sw_vers"]),
        "source_checkout_head": command_info(["git", "rev-parse", "HEAD"], root),
        "clang": command_info(["clang", "--version"]),
        "cmake_config": config,
        "objdump_version": command_info([str(binary), "--version"]),
        "objdump_sha256": fingerprint(binary),
        "flags": FLAGS, "seed": args.seed, "mode": args.mode,
        "blocks": args.blocks, "timeout_per_invocation_s": args.timeout,
        "workloads": args.workload, "cases": {key: CASES[key] for key in args.cases},
    }


def measure_workload(binary, root, name, records, args, run_root, writer, stream):
    files = [item["path"] for item in records]
    input_bytes = sum(item["bytes"] for item in records)
    logs_root = run_root / "logs" / name
    logs_root.mkdir(parents=True)
    rng = random.Random(f"{args.seed}:{name}")
    ordered_blocks = []
    for _ in range(args.blocks):
        cases = args.cases[:]
        rng.shuffle(cases)
        ordered_blocks.append(cases)
    runs = itertools.chain(
        [("warmup", 0, 1, "direct")],
        (("measured", i, order, case)
         for i, cases in enumerate(ordered_blocks, 1)
         for order, case in enumerate(cases, 1)),
    )
    with tempfile.TemporaryDirectory(prefix=f"{name}-oracle-", dir=run_root) as oracle_dir:
        oracle = Path(oracle_dir) / "direct.txt"
        reference_hash = None
        for phase, block, order, case in runs:
            batch, workers, _ = CASES[case]
            log_dir = logs_root / f"{phase}-{block:02d}-{order:02d}-{case}"
            log_dir.mkdir()
            row = {"workload": name, "phase": phase, "block": block, "order": order,
                   "case": case, "batch_size": batch, "workers": workers,
                   "files": len(files), "input_bytes": input_bytes, "status": "failed"}
            try:
                with tempfile.TemporaryDirectory(prefix="round-", dir=run_root) as tmp:
                    scratch = Path(tmp)
                    output = oracle if phase == "warmup" else scratch / "report.txt"
                    row.update(timed_report(binary, root, files, case, args.timeout,
                                            scratch, output, log_dir))
                    row.update(output_bytes=output.stat().st_size, sha256=fingerprint(output))
                    if phase == "warmup":
                        verify_headers(output, files)
                        reference_hash = row["sha256"]
                    elif block == 1:
                        verify_headers(output, files)
                        if not equal_bytes(output, oracle):
                            raise ValueError("report differs byte-for-byte from the serial oracle")
                    if row["sha256"] != reference_hash:
                        raise ValueError("report SHA-256 differs from the serial oracle")
                    row["status"] = "ok"
            except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
                row["message"] = str(error)
                write_json(log_dir / "failure.json", row)
            writer.writerow(row)
            stream.flush()
            print(f"{name:8s} {phase:8s} block={block} {case:10s} "
                  f"{row.get('wall_s', 0):.3f}s {row['status']}", flush=True)
            if not any(log_dir.iterdir()):
                log_dir.rmdir()
            if row["status"] != "ok":
                raise RuntimeError(f"{name}/{case}: {row['message']}; experiment stopped, see {run_root}")


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="new directory; never overwritten")
    parser.add_argument("--mode", choices=("quick", "full"), default="quick")
    parser.add_argument("--workload", choices=tuple(WORKLOADS), nargs="+")
    parser.add_argument("--blocks", type=int)
    parser.add_argument("--seed", type=int, default=1214)
    parser.add_argument("--timeout", type=float, default=180, help="seconds per llvm-objdump invocation")
    parser.add_argument("--scaling", action="store_true", help="add 2- and 8-worker cases to the four contrasts and direct control")
    args = parser.parse_args()
    if args.blocks is None:
        args.blocks = 7 if args.mode == "full" else 1
    if args.blocks < 1 or not args.timeout > 0 or not args.timeout < float("inf"):
        parser.error("--blocks and --timeout must be positive and finite")
    args.workload = list(dict.fromkeys(args.workload or WORKLOADS))
    args.cases = list(CASES) if args.scaling else list(CASES)[:5]
    return args


def main():
    args = parse_args()
    root = args.build_dir.resolve(strict=True)
    binary = root / "bin" / "llvm-objdump"
    if not binary.is_file() or not os.access(binary, os.X_OK):
        raise ValueError(f"missing executable: {binary}")
    print(f"Preparing {args.mode} workload manifests…", flush=True)
    manifests = {name: inventory(root, WORKLOADS[name], 9 if args.mode == "quick" else None)
                 for name in args.workload}
    if args.mode == "full" and any(len(items) < 9 for items in manifests.values()):
        raise ValueError("full mode requires built datasets of at least 9 objects per workload")
    run_root = args.output.resolve()
    run_root.mkdir(parents=True, exist_ok=False)
    write_json(run_root / "environment.json", environment(root, binary, args))
    write_json(run_root / "inputs.json", manifests)
    with (run_root / "rounds.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, FIELDS)
        writer.writeheader()
        for name, records in manifests.items():
            measure_workload(binary, root, name, records, args, run_root, writer, stream)
    for name, records in manifests.items():
        if records != inventory(root, WORKLOADS[name], 9 if args.mode == "quick" else None):
            raise ValueError(f"{name} inputs changed during the experiment; do not use these results")
    (run_root / "complete").write_text("All rounds and input checks passed.\n", encoding="utf-8")
    print(f"Results: {run_root}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError) as error:
        sys.exit(str(error))
