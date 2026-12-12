#!/usr/bin/env python3
"""Validate the run bundle; regenerate descriptive statistics and the wall-time chart."""

import argparse
import csv
from html import escape
import json
from pathlib import Path
import statistics as stats
import sys


LABELS = {
    "baseline": "Serial one-file (spool)", "batch": "Serial batch of 8",
    "parallel": "4 workers, one-file jobs", "combined": "4 workers, batches of 8",
    "direct": "Serial one-file (direct)", "batch-j2": "2 workers, batches of 8",
    "batch-j8": "8 workers, batches of 8",
}


def quartiles(values):
    med = stats.median(values)
    q1, _, q3 = stats.quantiles(values, method="inclusive") if len(values) > 1 else (med, med, med)
    return (q1, med, q3)


def load_run(root):
    if not (root / "complete").is_file():
        raise ValueError(f"Incomplete or invalid run: {root}")
    config = json.loads((root / "environment.json").read_text(encoding="utf-8"))
    manifests = json.loads((root / "inputs.json").read_text(encoding="utf-8"))
    groups = {name: {} for name in config["workloads"]}
    oracles = {}
    with (root / "rounds.csv").open(newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            name = row["workload"]
            if row["status"] != "ok":
                raise ValueError(f"Failed row: {row}")
            if int(row["files"]) != len(manifests[name]):
                raise ValueError(f"Unexpected file count for {name}")
            if row["phase"] == "warmup" and row["case"] == "direct" and name not in oracles:
                oracles[name] = (row["sha256"], row["output_bytes"])
                continue
            block, case = int(row["block"]), row["case"]
            if row["phase"] != "measured" or (block, case) in groups[name]:
                raise ValueError(f"Unexpected or duplicate row: {row}")
            groups[name][block, case] = row
    expected = {(block, case) for block in range(1, config["blocks"] + 1) for case in config["cases"]}
    for name, rows in groups.items():
        if set(rows) != expected or any((r["sha256"], r["output_bytes"]) != oracles.get(name) for r in rows.values()):
            raise ValueError(f"Missing cases or non-equivalent outputs for {name}")
    return config, groups


def summarize(config, groups):
    rows = []
    interactions = []
    for name, data in groups.items():
        count = config["blocks"]
        blocks = range(1, count + 1)
        def wall(i, case):
            return float(data[i, case]["wall_s"])
        for case in config["cases"]:
            group = [data[i, case] for i in blocks]
            runtime = [wall(i, case) for i in blocks]
            q1, med, q3 = quartiles(runtime)
            child_user = [float(r["child_user_s"]) for r in group]
            child_sys = [float(r["child_system_s"]) for r in group]
            rows.append({
                "workload": name, "case": case, "n": count,
                "q1_wall_s": q1, "median_wall_s": med, "q3_wall_s": q3,
                "speedup_vs_spool": stats.median(wall(i, "baseline") for i in blocks) / med,
                "speedup_vs_direct": stats.median(wall(i, "direct") for i in blocks) / med,
                "paired_median_speedup_vs_spool": stats.median(wall(i, "baseline") / wall(i, case) for i in blocks),
                "wins_vs_spool": sum(wall(i, case) < wall(i, "baseline") for i in blocks),
                "median_child_user_s": stats.median(child_user),
                "median_child_system_s": stats.median(child_sys),
                "median_child_cpu_s": stats.median(u + s for u, s in zip(child_user, child_sys)),
                "median_child_cpu_over_wall": stats.median((u + s) / w for u, s, w in zip(child_user, child_sys, runtime)),
                "median_driver_cpu_s": stats.median(float(r["driver_cpu_s"]) for r in group),
                "launches": group[0]["launches"], "files": group[0]["files"],
                "output_bytes": group[0]["output_bytes"], "sha256": group[0]["sha256"],
            })
        interactions.append({
            "workload": name, "n": count,
            "paired_median_interaction": stats.median(wall(i, "baseline") * wall(i, "combined") /
                (wall(i, "batch") * wall(i, "parallel")) for i in blocks),
            "combined_wins_vs_parallel": sum(wall(i, "combined") < wall(i, "parallel") for i in blocks),
        })
    return rows, interactions


def to_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, rows[0].keys())
        writer.writeheader()
        for row in rows:
            writer.writerow({k: f"{v:.6f}" if isinstance(v, float) else v for k, v in row.items()})


def svg_chart(path, rows):
    workloads = list(dict.fromkeys(row["workload"] for row in rows))
    cases = list(dict.fromkeys(row["case"] for row in rows))
    x0, plot_w = 222, 550
    max_s = max(row["q3_wall_s"] for row in rows)
    tick = 5 if max_s > 10 else (1 if max_s > 2 else 0.25)
    bound = (int(max_s / tick) + 1) * tick
    panel = 49 + 30 * len(cases)
    height = 79 + panel * len(workloads)
    out = ['<svg xmlns="http://www.w3.org/2000/svg" width="850" '
           f'height="{height}" viewBox="0 0 850 {height}" role="img" aria-labelledby="title desc">',
           '<title id="title">LLVM object disassembly wall time</title>',
           '<desc id="desc">Horizontal bars show median seconds. Whiskers are first and third quartiles.</desc>',
           f'<rect width="850" height="{height}" fill="#f7f9fc"/>',
           '<g font-family="system-ui,sans-serif" fill="#142335">',
           '<text x="22" y="31" font-size="22" font-weight="700">End-to-end disassembly time</text>',
           '<text x="22" y="54" font-size="13">Median seconds; whiskers: Q1–Q3. Lower is better.</text>']
    colors = {"baseline": "#64748b", "direct": "#64748b", "batch": "#337db7",
              "parallel": "#337db7", "combined": "#087f75"}
    for index, name in enumerate(workloads):
        top = 70 + panel * index
        records = [r for r in rows if r["workload"] == name]
        bottom = top + 28 + 30 * len(records)
        out.append(f'<text x="22" y="{top+14}" font-size="15" font-weight="700">{escape(name)} · n={records[0]["n"]}</text>')
        for i in range(round(bound / tick) + 1):
            x = x0 + i * tick / bound * plot_w
            out.append(f'<path d="M {x} {top+26} V {bottom}" stroke="#d4dce6"/>')
            out.append(f'<text x="{x}" y="{bottom+16}" text-anchor="middle" font-size="11">{i*tick:g}</text>')
        for i, r in enumerate(records):
            y = top + 40 + 30 * i
            q1, med, q3 = (r[k] for k in ("q1_wall_s", "median_wall_s", "q3_wall_s"))
            x1, xm, x3 = (x0 + s * plot_w / bound for s in (q1, med, q3))
            out.extend((
                f'<text x="22" y="{y+4}" font-size="12">{escape(LABELS[r["case"]])}</text>',
                f'<rect x="{x0}" y="{y-6}" width="{xm-x0}" height="12" fill="{colors.get(r["case"], "#589e97")}"/>',
                f'<path d="M {x1} {y} H {x3} M {x1} {y-5} V {y+5} M {x3} {y-5} V {y+5}" stroke="#142335" stroke-width="1.6"/>',
                f'<text x="{max(xm,x3)+8}" y="{y+4}" font-size="11">{med:.2f}</text>',
            ))
    out.extend(('</g>', '</svg>'))
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    config, groups = load_run(args.run)
    rows, interactions = summarize(config, groups)
    to_csv(args.run / "summary.csv", rows)
    to_csv(args.run / "interactions.csv", interactions)
    svg_chart(args.run / "wall-time.svg", rows)
    for r in rows:
        print(f"{r['workload']:8s} {r['case']:10s} {r['median_wall_s']:7.3f}s "
              f"[{r['q1_wall_s']:.3f}, {r['q3_wall_s']:.3f}] "
              f"{r['speedup_vs_spool']:.3f}x / {r['speedup_vs_direct']:.3f}x; "
              f"CPU/wall {r['median_child_cpu_over_wall']:.2f}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError) as error:
        sys.exit(str(error))
