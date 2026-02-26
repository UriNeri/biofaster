#!/usr/bin/env python3
"""Generate benchmark charts and plots/index.html from latest benchmark results."""

from __future__ import annotations

import csv
import json
import os
import re
import traceback
from pathlib import Path

import polars as pl
from lets_plot import (
    LetsPlot,
    aes,
    element_text,
    facet_grid,
    geom_bar,
    geom_boxplot,
    geom_errorbar,
    geom_line,
    geom_point,
    ggplot,
    ggsize,
    labs,
    position_dodge,
    scale_color_manual,
    scale_fill_manual,
    scale_shape_manual,
    theme,
)

LetsPlot.setup_html()


def find_latest_results_dir() -> Path | None:
    results_dir = Path("benchmark_results")
    if not results_dir.exists():
        return None
    subdirs = sorted([directory for directory in results_dir.iterdir() if directory.is_dir()])
    return subdirs[-1] if subdirs else None


def load_hyperfine_results(json_path: Path) -> dict:
    with open(json_path, "r") as file_handle:
        return json.load(file_handle)


def parse_benchmark_data(json_path: Path) -> pl.DataFrame:
    try:
        payload = load_hyperfine_results(json_path)
    except Exception:
        return pl.DataFrame(
            schema={
                "command": pl.Utf8,
                "mean": pl.Float64,
                "stddev": pl.Float64,
                "median": pl.Float64,
                "min": pl.Float64,
                "max": pl.Float64,
                "times": pl.List(pl.Float64),
            }
        )

    rows = []
    for result in payload.get("results", []):
        mean = result.get("mean")
        if mean is None:
            continue

        exit_codes = result.get("exit_codes", [])
        if exit_codes and any(code != 0 for code in exit_codes):
            continue

        rows.append(
            {
                "command": str(result.get("command", "unknown")),
                "mean": float(mean),
                "stddev": float(result.get("stddev", 0.0) or 0.0),
                "median": float(result.get("median", mean)),
                "min": float(result.get("min", mean)),
                "max": float(result.get("max", mean)),
                "times": result.get("times", [float(mean)]),
            }
        )

    if not rows:
        return pl.DataFrame(
            schema={
                "command": pl.Utf8,
                "mean": pl.Float64,
                "stddev": pl.Float64,
                "median": pl.Float64,
                "min": pl.Float64,
                "max": pl.Float64,
                "times": pl.List(pl.Float64),
            }
        )

    return pl.DataFrame(rows)


def collect_results(results_dir: Path):
    all_data = {}
    available_results = {}

    for json_path in sorted(results_dir.rglob("*.json")):
        if json_path.name == "system_info.json":
            continue
        if json_path.parent == results_dir:
            continue

        size = json_path.parent.name
        key = f"{size}_{json_path.stem}"
        try:
            df = parse_benchmark_data(json_path)
            all_data[key] = df
            available_results[key] = json_path
        except Exception:
            print(f"Warning: failed to parse {json_path}")
            traceback.print_exc()

    return all_data, available_results


def _parse_benchmark_key(name: str):
    parts = name.lower().split("_")
    if len(parts) < 3:
        return None
    size, cache, compression = parts[0], parts[1], parts[2]
    if cache not in {"hot", "cold"}:
        return None
    if compression not in {"raw", "gz", "bgz"}:
        return None
    return size, cache, compression


def _rows_to_dict(rows: list[dict]) -> dict:
    if not rows:
        return {}
    keys = list(rows[0].keys())
    return {key: [row.get(key) for row in rows] for key in keys}


def _all_tools(data_dict: dict) -> list[str]:
    tools = set()
    for df in data_dict.values():
        if len(df) > 0:
            tools.update(df["command"].to_list())
    return sorted(tools)


def build_tool_style_map(data_dict: dict) -> dict:
    tools = _all_tools(data_dict)
    colors = [
        "#1f77b4",
        "#ff7f0e",
        "#2ca02c",
        "#d62728",
        "#9467bd",
        "#8c564b",
        "#e377c2",
        "#7f7f7f",
        "#bcbd22",
        "#17becf",
        "#264653",
        "#2a9d8f",
        "#e9c46a",
        "#f4a261",
        "#e76f51",
        "#4c78a8",
        "#f58518",
        "#54a24b",
        "#eeca3b",
        "#b279a2",
    ]
    shapes = [0, 1, 2, 3, 4, 5, 15, 16, 17, 18, 8, 9, 10, 11, 12, 13]

    style_map = {}
    for index, tool in enumerate(tools):
        style_map[tool] = {
            "color": colors[index % len(colors)],
            "shape": shapes[index % len(shapes)],
        }

    plots_dir = Path("plots")
    plots_dir.mkdir(exist_ok=True)
    with open(plots_dir / "parser_style_map.json", "w") as file_handle:
        json.dump(style_map, file_handle, indent=2)

    return style_map


def _base_theme():
    return theme(axis_text_x=element_text(angle=45, hjust=1))


def _size_value(size_label: str) -> float:
    try:
        return float(size_label.lower().replace("m", ""))
    except Exception:
        return 1e9


def get_file_size_bytes(result_json_path: Path):
    try:
        data_dir = Path("test-data")
        parent_dir = result_json_path.parent.name
        stem = result_json_path.stem

        if "_bgz" in stem:
            suffix = ".fastq_bgzipped.gz"
        elif "_gz" in stem:
            suffix = ".fastq.gz"
        elif "_raw" in stem:
            suffix = ".fastq"
        else:
            return None

        file_path = data_dir / f"{parent_dir}{suffix}"
        if not file_path.exists():
            return None
        return file_path.stat().st_size
    except Exception:
        return None


def plot_mean_times(data_dict: dict, style_map: dict, cache_type: str):
    rows = []
    for key, df in data_dict.items():
        if len(df) == 0:
            continue
        parsed = _parse_benchmark_key(key)
        if parsed is None:
            continue
        size, cache, compression = parsed
        if cache != cache_type:
            continue
        for row in df.iter_rows(named=True):
            mean = float(row["mean"])
            stddev = float(row.get("stddev") or 0.0)
            rows.append(
                {
                    "tool": row["command"],
                    "mean": mean,
                    "stddev": stddev,
                    "ymin": max(0.0, mean - stddev),
                    "ymax": mean + stddev,
                    "size": size,
                    "compression": compression,
                }
            )

    if not rows:
        return None

    plot_data = _rows_to_dict(rows)
    color_values = {tool: style["color"] for tool, style in style_map.items()}

    plot = (
        ggplot(plot_data, aes(x="tool", y="mean", fill="tool", color="tool"))
        + geom_bar(stat="identity", position=position_dodge(width=0.85), width=0.75)
        + geom_errorbar(aes(ymin="ymin", ymax="ymax"), width=0.22, position=position_dodge(width=0.85))
        + facet_grid(y="size", x="compression", scales="free_y")
        + scale_fill_manual(values=color_values)
        + scale_color_manual(values=color_values)
        + labs(title=f"Execution Time Comparison ({cache_type.title()} Cache)", x="Parser", y="Time (s)")
        + ggsize(1450, 920)
        + _base_theme()
    )

    output_path = Path("plots") / f"mean_execution_times_{cache_type}.html"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(plot.to_html(), encoding="utf-8")
    if cache_type == "hot":
        pdf_output_path = Path("plots") / f"mean_execution_times_{cache_type}.pdf"
        plot.to_pdf(str(pdf_output_path))
    return plot


def compare_file_formats(all_data: dict, style_map: dict):
    rows = []
    label_map = {"raw": "Raw FASTQ", "gz": "Gzipped FASTQ", "bgz": "BGZipped FASTQ"}

    for key, df in all_data.items():
        if len(df) == 0:
            continue
        parsed = _parse_benchmark_key(key)
        if parsed is None:
            continue
        size, cache, compression = parsed
        if cache != "hot" or compression not in label_map:
            continue

        for row in df.iter_rows(named=True):
            mean = float(row["mean"])
            stddev = float(row.get("stddev") or 0.0)
            rows.append(
                {
                    "tool": row["command"],
                    "mean": mean,
                    "ymin": max(0.0, mean - stddev),
                    "ymax": mean + stddev,
                    "size": size,
                    "file_type": label_map[compression],
                }
            )

    if not rows:
        return None

    plot_data = _rows_to_dict(rows)
    color_values = {tool: style["color"] for tool, style in style_map.items()}

    plot = (
        ggplot(plot_data, aes(x="tool", y="mean", fill="tool", color="tool"))
        + geom_bar(stat="identity", position=position_dodge(width=0.85), width=0.72)
        + geom_errorbar(aes(ymin="ymin", ymax="ymax"), width=0.2, position=position_dodge(width=0.85))
        + facet_grid(y="size", x="file_type", scales="free_y")
        + scale_fill_manual(values=color_values)
        + scale_color_manual(values=color_values)
        + labs(title="Raw vs Gzipped vs BGZipped (Hot Cache)", x="Parser", y="Time (s)")
        + ggsize(1450, 920)
        + _base_theme()
    )

    output_path = Path("plots") / "raw_vs_gzipped_comparison.html"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(plot.to_html(), encoding="utf-8")
    return plot


def plot_distributions(data_dict: dict, style_map: dict):
    rows = []
    for key, df in data_dict.items():
        if len(df) == 0:
            continue
        parsed = _parse_benchmark_key(key)
        if parsed is None:
            continue
        size, cache, compression = parsed
        if cache != "hot":
            continue

        for row in df.iter_rows(named=True):
            for time_value in row.get("times") or []:
                rows.append(
                    {
                        "tool": row["command"],
                        "time": float(time_value),
                        "size": size,
                        "compression": compression,
                    }
                )

    if not rows:
        return None

    plot_data = _rows_to_dict(rows)
    color_values = {tool: style["color"] for tool, style in style_map.items()}

    plot = (
        ggplot(plot_data, aes(x="tool", y="time", fill="tool", color="tool"))
        + geom_boxplot()
        + facet_grid(y="size", x="compression", scales="free_y")
        + scale_fill_manual(values=color_values)
        + scale_color_manual(values=color_values)
        + labs(title="Execution Time Distributions (Hot Cache)", x="Parser", y="Time (s)")
        + ggsize(1450, 920)
        + _base_theme()
    )

    output_path = Path("plots") / "execution_time_distributions.html"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(plot.to_html(), encoding="utf-8")
    return plot


def plot_test_size_scaling(all_data: dict, style_map: dict, cache_type: str, file_format: str):
    rows = []
    for key, df in all_data.items():
        if len(df) == 0:
            continue
        parsed = _parse_benchmark_key(key)
        if parsed is None:
            continue
        size, cache, compression = parsed
        if cache != cache_type or compression != file_format:
            continue

        size_value = _size_value(size)
        for row in df.iter_rows(named=True):
            rows.append(
                {
                    "tool": row["command"],
                    "size": size,
                    "size_value": size_value,
                    "mean": float(row["mean"]),
                }
            )

    if not rows:
        return None

    plot_data = _rows_to_dict(rows)
    color_values = {tool: style["color"] for tool, style in style_map.items()}
    shape_values = {tool: style["shape"] for tool, style in style_map.items()}
    display = {"raw": "Raw FASTQ", "gz": "Gzipped", "bgz": "BGZipped"}

    plot = (
        ggplot(plot_data, aes(x="size_value", y="mean", color="tool", shape="tool"))
        + geom_line()
        + geom_point(size=3)
        + scale_color_manual(values=color_values)
        + scale_shape_manual(values=shape_values)
        + labs(
            title=f"Performance Scaling: {cache_type.title()} Cache, {display.get(file_format, file_format)}",
            x="Test Size (Million Reads)",
            y="Time (s)",
        )
        + ggsize(1000, 620)
    )

    output_path = Path("plots") / f"test_size_scaling_{cache_type}_{file_format}.html"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(plot.to_html(), encoding="utf-8")
    return plot


def plot_throughput(all_data: dict, available_results: dict, style_map: dict, cache_type: str, file_format: str):
    rows = []
    for key, df in all_data.items():
        if len(df) == 0:
            continue
        parsed = _parse_benchmark_key(key)
        if parsed is None:
            continue
        size, cache, compression = parsed
        if cache != cache_type or compression != file_format:
            continue

        json_path = available_results.get(key)
        if not json_path:
            continue

        file_size_bytes = get_file_size_bytes(json_path)
        if not file_size_bytes:
            continue

        size_value = _size_value(size)
        file_size_gb = file_size_bytes / (1024 ** 3)

        for row in df.iter_rows(named=True):
            mean = float(row["mean"])
            if mean <= 0:
                continue
            stddev = float(row.get("stddev") or 0.0)
            throughput = file_size_gb / mean
            throughput_stddev = file_size_gb * stddev / (mean ** 2) if mean > 0 else 0.0
            rows.append(
                {
                    "tool": row["command"],
                    "size": size,
                    "size_value": size_value,
                    "throughput": throughput,
                    "ymin": max(0.0, throughput - throughput_stddev),
                    "ymax": throughput + throughput_stddev,
                }
            )

    if not rows:
        return None

    plot_data = _rows_to_dict(rows)
    color_values = {tool: style["color"] for tool, style in style_map.items()}
    shape_values = {tool: style["shape"] for tool, style in style_map.items()}
    display = {"raw": "Raw FASTQ", "gz": "Gzipped", "bgz": "BGZipped"}

    plot = (
        ggplot(plot_data, aes(x="size_value", y="throughput", color="tool", shape="tool"))
        + geom_line()
        + geom_point(size=3)
        + geom_errorbar(aes(ymin="ymin", ymax="ymax"), width=0.08)
        + scale_color_manual(values=color_values)
        + scale_shape_manual(values=shape_values)
        + labs(
            title=f"Throughput: {cache_type.title()} Cache, {display.get(file_format, file_format)}",
            x="Test Size (Million Reads)",
            y="Throughput (GB/s)",
        )
        + ggsize(1000, 620)
    )

    output_path = Path("plots") / f"throughput_{cache_type}_{file_format}.html"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(plot.to_html(), encoding="utf-8")
    return plot


def _collect_numeric_rows(results_dir: Path) -> list[dict]:
    rows = []
    for json_path in sorted(results_dir.rglob("*.json")):
        if json_path.name == "system_info.json" or json_path.parent == results_dir:
            continue

        size = json_path.parent.name
        stem = json_path.stem
        parts = stem.split("_")
        if len(parts) < 2:
            continue

        cache = parts[0]
        compression = parts[1]
        if cache not in {"hot", "cold"}:
            continue

        try:
            with open(json_path, "r") as file_handle:
                payload = json.load(file_handle)
        except Exception:
            continue

        for result in payload.get("results", []):
            mean = result.get("mean")
            if mean is None:
                continue
            stddev = result.get("stddev", 0.0)
            rows.append(
                {
                    "size": size,
                    "cache": cache,
                    "compression": compression,
                    "tool": str(result.get("command", "unknown")),
                    "mean_s": float(mean),
                    "stddev_s": float(stddev) if stddev is not None else 0.0,
                    "min_s": float(result.get("min", mean)),
                    "max_s": float(result.get("max", mean)),
                }
            )
    return rows


def _build_top_table_html(rows: list[dict], cache: str, compression: str) -> str:
    filtered = [r for r in rows if r["cache"] == cache and r["compression"] == compression]
    if not filtered:
        return f"<p>No data found for {cache} / {compression}.</p>"

    by_size: dict[str, list[dict]] = {}
    for row in filtered:
        by_size.setdefault(row["size"], []).append(row)

    def size_key(size_label: str) -> float:
        try:
            return float(size_label.lower().replace("m", ""))
        except Exception:
            return 1e9

    body_rows = []
    for size in sorted(by_size.keys(), key=size_key):
        winner = sorted(by_size[size], key=lambda item: item["mean_s"])[0]
        body_rows.append(
            f"<tr><td>{size}</td><td>{winner['tool']}</td><td>{winner['mean_s']:.4f}</td><td>{winner['stddev_s']:.4f}</td></tr>"
        )

    return (
        '<table class="metrics-table">'
        '<thead><tr><th>Size</th><th>Fastest Tool</th><th>Mean (s)</th><th>Stddev (s)</th></tr></thead>'
        f"<tbody>{''.join(body_rows)}</tbody>"
        "</table>"
    )


def _build_full_table_html(rows: list[dict]) -> str:
    if not rows:
        return "<p>No benchmark rows found.</p>"

    sorted_rows = sorted(
        rows,
        key=lambda item: (
            item["cache"],
            item["compression"],
            item["size"],
            item["mean_s"],
        ),
    )

    body_rows = []
    for row in sorted_rows:
        body_rows.append(
            "<tr>"
            f"<td>{row['size']}</td>"
            f"<td>{row['cache']}</td>"
            f"<td>{row['compression']}</td>"
            f"<td>{row['tool']}</td>"
            f"<td>{row['mean_s']:.4f}</td>"
            f"<td>{row['stddev_s']:.4f}</td>"
            f"<td>{row['min_s']:.4f}</td>"
            f"<td>{row['max_s']:.4f}</td>"
            "</tr>"
        )

    return (
        '<div class="table-scroll">'
        '<table class="metrics-table">'
        '<thead><tr><th>Size</th><th>Cache</th><th>Compression</th><th>Tool</th><th>Mean (s)</th><th>Stddev (s)</th><th>Min (s)</th><th>Max (s)</th></tr></thead>'
        f"<tbody>{''.join(body_rows)}</tbody>"
        "</table></div>"
    )


def _build_csv_table_html(csv_path: Path) -> str:
    if not csv_path.exists():
        return "<p>`benchmark_summary.csv` not found.</p>"

    with open(csv_path, "r", newline="") as file_handle:
        reader = csv.reader(file_handle)
        rows = list(reader)

    if not rows:
        return "<p>`benchmark_summary.csv` is empty.</p>"

    header = rows[0]
    content = rows[1:201]
    head_html = "".join([f"<th>{h}</th>" for h in header])
    body_html = "".join(["<tr>" + "".join([f"<td>{cell}</td>" for cell in row]) + "</tr>" for row in content])

    return (
        '<div class="table-scroll">'
        '<table class="metrics-table">'
        f"<thead><tr>{head_html}</tr></thead>"
        f"<tbody>{body_html}</tbody>"
        "</table></div>"
    )


def _iframe_or_notice(filename: str, title: str, available_files: set[str]) -> str:
    if filename not in available_files:
        return f'<div class="chart-missing">{title}: file <code>{filename}</code> not found.</div>'
    return (
        f'<iframe class="chart-frame" src="{filename}" title="{title}" loading="lazy"></iframe>'
        f'<a href="{filename}" target="_blank" class="standalone-link">Open Full Screen →</a>'
    )


def generate_system_info_html(system_info: dict) -> str:
    if not system_info:
        return """
            <div id=\"system-info\" class=\"section\">
                <h2>System Information</h2>
                <p>System information not available. Run benchmarks to capture system details.</p>
            </div>
        """

    display_fields = [
        ("os", "Operating System"),
        ("kernel", "Kernel"),
        ("cpu", "CPU"),
        ("cpu_cores", "CPU Cores"),
        ("ram", "Total RAM"),
        ("filesystem", "Filesystem Type"),
        ("disk_available", "Available Disk"),
        ("python_version", "Python Version"),
        ("hyperfine_version", "Hyperfine Version"),
        ("java_version", "Java Version"),
        ("benchmark_date", "Benchmark Date"),
    ]

    items_html = ""
    known_keys = [item[0] for item in display_fields]
    for key, label in display_fields:
        value = system_info.get(key)
        if value:
            display_value = str(value)
            if len(display_value) > 120:
                display_value = display_value[:120] + "..."
            items_html += f'<li><strong>{label}:</strong> {display_value}</li>'

    for key, value in system_info.items():
        if key in known_keys or not value:
            continue
        display_value = str(value)
        if len(display_value) > 120:
            display_value = display_value[:120] + "..."
        items_html += f'<li><strong>{key.replace("_", " ").title()}:</strong> {display_value}</li>'

    return f"""
        <div id=\"system-info\" class=\"section\">
            <h2>System Information</h2>
            <p>Benchmark system specifications (<a href=\"system_info.json\" target=\"_blank\">view full JSON</a>):</p>
            <ul>{items_html}</ul>
        </div>
    """


def generate_description_html() -> str:
    return """
        <div id=\"description\" class=\"section\">
            <h2>Description</h2>
            <p>
                This report summarizes parser performance across cache states, input compression formats,
                and dataset sizes.
            </p>
            <ul>
                <li><strong>Hot cache</strong> measurements are taken after prior reads warm file-system caches, reducing storage-latency (i/o) effects. Note that not all sizes on all the system I tested this actually fit in RAM so for the non NFS runs the >few gbs files results are essentially from disk. </li>
                <li><strong>Cold cache</strong> measurements are taken without warmed caches, emphasizing end-to-end read + parse behavior from storage ("from disk").</li>
                <li><strong>Raw, gzipped, and BGZipped</strong> comparisons isolate decompression overhead and format-specific access costs. Note - not all tools support decompression out of the box - they fail and are omitted later</li>
                <li><strong>Execution time</strong> charts report elapsed time in seconds for each parser/configuration. Mean values are shown (collected from hypferfine, and do not include the warm-up runs (if done)). </li>
                <li><strong>Throughput</strong> charts convert elapsed time to GB/s using observed input file sizes.</li>
            </ul>
        </div>
    """


def _redact_slurm_stdout(content: str) -> str:
    redacted = content

    pwd_candidates = set()

    env_pwd = os.environ.get("PWD", "")
    if env_pwd:
        pwd_candidates.add(env_pwd)

    cwd_path = str(Path.cwd())
    if cwd_path:
        pwd_candidates.add(cwd_path)

    try:
        resolved_cwd = str(Path.cwd().resolve())
        if resolved_cwd:
            pwd_candidates.add(resolved_cwd)
    except Exception:
        pass

    for pwd_value in sorted(pwd_candidates, key=len, reverse=True):
        redacted = redacted.replace(pwd_value, "[REDACTED_PATH]")

    key_line_patterns = [
        (r"(?im)^(\s*(?:hostname|host)\s*[:=]\s*).*$", r"\1[REDACTED_HOSTNAME]"),
        (r"(?im)^(\s*qos\s*[:=]\s*).*$", r"\1[REDACTED_QOS]"),
        (r"(?im)^(\s*(?:account|partition|user|username|nodelist|cluster|submitdir)\s*[:=]\s*).*$", r"\1[REDACTED]"),
    ]
    for pattern, replacement in key_line_patterns:
        redacted = re.sub(pattern, replacement, redacted)

    flag_patterns = [
        (r"(--qos(?:=|\s+))\S+", r"\1[REDACTED_QOS]"),
        (r"(--account(?:=|\s+))\S+", r"\1[REDACTED]"),
        (r"(--partition(?:=|\s+))\S+", r"\1[REDACTED]"),
        (r"(--nodelist(?:=|\s+))\S+", r"\1[REDACTED]"),
        (r"(--chdir(?:=|\s+))\S+", r"\1[REDACTED_PATH]"),
        (r"(-A\s+)\S+", r"\1[REDACTED]"),
    ]
    for pattern, replacement in flag_patterns:
        redacted = re.sub(pattern, replacement, redacted)

    redacted = re.sub(r"(?<!https:)(?<!http:)(?<!ftp:)(?<!file:)(?:/[A-Za-z0-9._-]+){2,}", "[REDACTED_PATH]", redacted)

    return redacted


def generate_index_html(results_dir: Path, output_path: Path = Path("plots/index.html")):
    plots_dir = Path("plots")
    plots_dir.mkdir(exist_ok=True)

    system_info = {}
    system_info_path = results_dir / "system_info.json"
    if system_info_path.exists():
        with open(system_info_path, "r") as file_handle:
            system_info = json.load(file_handle)

    target_system_path = plots_dir / "system_info.json"
    if system_info_path.exists():
        target_system_path.write_text(system_info_path.read_text())

    summary_txt = results_dir / "SUMMARY.txt"
    target_summary_path = plots_dir / "SUMMARY.txt"
    if summary_txt.exists():
        target_summary_path.write_text(summary_txt.read_text())

    slurm_stdout = Path("slurm.out")
    target_slurm_stdout = plots_dir / "slurm.out"
    if slurm_stdout.exists():
        redacted_slurm_stdout = _redact_slurm_stdout(slurm_stdout.read_text())
        target_slurm_stdout.write_text(redacted_slurm_stdout)

    copied_benchmark_run_log = None
    benchmark_run_logs = sorted(Path(".").glob("benchmark_run_*.log"), key=lambda file_path: file_path.stat().st_mtime, reverse=True)
    if benchmark_run_logs:
        source_benchmark_run_log = benchmark_run_logs[0]
        copied_benchmark_run_log = source_benchmark_run_log.name
        target_benchmark_run_log = plots_dir / copied_benchmark_run_log
        redacted_benchmark_run_log = _redact_slurm_stdout(source_benchmark_run_log.read_text())
        target_benchmark_run_log.write_text(redacted_benchmark_run_log)

    available_files = {file_path.name for file_path in plots_dir.iterdir() if file_path.is_file()}
    numeric_rows = _collect_numeric_rows(results_dir)

    data_files_html = ""
    for file_name, label in [
        ("benchmark_summary.csv", "Complete results in CSV format"),
        ("SUMMARY.txt", "Benchmark configuration and metadata"),
        ("system_info.json", "Full system specifications (JSON)"),
        ("slurm.out", "SLURM standard output log"),
        ("parser_style_map.json", "Tool → color+symbol mapping"),
    ]:
        if file_name in available_files:
            data_files_html += f'<li><a href="{file_name}" target="_blank">{file_name}</a> - {label}</li>'

    if copied_benchmark_run_log and copied_benchmark_run_log in available_files:
        data_files_html += (
            f'<li><a href="{copied_benchmark_run_log}" target="_blank">{copied_benchmark_run_log}</a> '
            "- Benchmark run log (redacted)</li>"
        )

    chart_files = [
        ("mean_execution_times_hot.html", "Mean Execution Times (Hot)"),
        ("mean_execution_times_cold.html", "Mean Execution Times (Cold)"),
        ("execution_time_distributions.html", "Time Distributions"),
        ("raw_vs_gzipped_comparison.html", "Raw vs Gzipped vs BGZipped"),
        ("test_size_scaling_hot_raw.html", "Scaling (Hot Raw)"),
        ("test_size_scaling_hot_gz.html", "Scaling (Hot Gzipped)"),
        ("test_size_scaling_hot_bgz.html", "Scaling (Hot BGZip)"),
        ("test_size_scaling_cold_raw.html", "Scaling (Cold Raw)"),
        ("test_size_scaling_cold_gz.html", "Scaling (Cold Gzipped)"),
        ("test_size_scaling_cold_bgz.html", "Scaling (Cold BGZip)"),
        ("throughput_hot_raw.html", "Throughput (Hot Raw)"),
        ("throughput_hot_gz.html", "Throughput (Hot Gzipped)"),
        ("throughput_hot_bgz.html", "Throughput (Hot BGZip)"),
        ("throughput_cold_raw.html", "Throughput (Cold Raw)"),
        ("throughput_cold_gz.html", "Throughput (Cold Gzipped)"),
        ("throughput_cold_bgz.html", "Throughput (Cold BGZip)"),
    ]
    charts_html = "".join(
        [f'<li><a href="{filename}" target="_blank">{title}</a></li>' for filename, title in chart_files if filename in available_files]
    )

    html_content = f"""<!DOCTYPE html>
<html lang=\"en\">
<head>
    <meta charset=\"UTF-8\">
    <meta name=\"viewport\" content=\"width=device-width, initial-scale=1.0\">
    <title>FASTQ Parser Benchmark Results</title>
    <style>
        body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Arial, sans-serif; line-height: 1.6; color: #333; background: #f4f6fb; margin: 0; }}
        .container {{ max-width: 1500px; margin: 0 auto; background: white; }}
        header {{ background: #3f51b5; color: white; padding: 28px 40px; }}
        .content {{ padding: 28px 40px; }}
        .section {{ margin-bottom: 28px; padding: 22px; background: #f8f9fc; border-radius: 8px; border-left: 4px solid #3f51b5; }}
        .chart-frame {{ width: 100%; min-height: 520px; border: 1px solid #dbe1ee; border-radius: 8px; background: white; }}
        .chart-missing {{ color: #9a1f1f; background: #fff2f2; padding: 12px; border-radius: 6px; border: 1px solid #ffc9c9; }}
        .standalone-link {{ display: inline-block; margin-top: 10px; color: white; background: #3f51b5; padding: 8px 14px; border-radius: 6px; text-decoration: none; }}
        .toc a {{ color: #3f51b5; text-decoration: none; }}
        .metrics-table {{ width: 100%; border-collapse: collapse; font-size: 0.92rem; }}
        .metrics-table th, .metrics-table td {{ border: 1px solid #d8deea; padding: 6px 8px; text-align: left; }}
        .metrics-table th {{ background: #e9efff; position: sticky; top: 0; }}
        .table-scroll {{ overflow: auto; max-height: 520px; background: white; border: 1px solid #d8deea; border-radius: 8px; }}
        footer {{ background: #253048; color: #f3f5fb; padding: 24px 40px; }}
        code {{ background: #edf2ff; padding: 1px 6px; border-radius: 4px; }}
        ul {{ margin: 0; padding-left: 20px; }}
    </style>
</head>
<body>
    <div class=\"container\">
        <header>
            <h1> FASTQ Parser Benchmark Results</h1>
            <p>Performance comparison of FASTQ parsers using hyperfine</p>
        </header>
        <div class=\"content\">
            <div class=\"section toc\">
                <h2> Table of Contents</h2>
                <ul>
                    <li><a href=\"#description\">Description</a></li>
                    <li><a href=\"#charts\">Charts</a></li>
                    <li><a href=\"#tables\">Benchmark Tables</a></li>
                    <li><a href=\"#resources\">Additional Resources</a></li>
                    <li><a href=\"#system-info\">System Information</a></li>
                </ul>
            </div>

            {generate_description_html()}

            <div id=\"charts\" class=\"section\">
                <h2> Charts</h2>
                <h3> Mean Execution Times (Hot)</h3>
                {_iframe_or_notice("mean_execution_times_hot.html", "Mean Execution Times Hot", available_files)}
                <h3 style=\"margin-top:20px;\"> Raw vs Gzipped vs BGZipped</h3>
                {_iframe_or_notice("raw_vs_gzipped_comparison.html", "Raw vs Gzipped vs BGZipped", available_files)}
                <h3 style=\"margin-top:20px;\"> Throughput (Hot Raw)</h3>
                {_iframe_or_notice("throughput_hot_raw.html", "Throughput Hot Raw", available_files)}
                <h3 style=\"margin-top:20px;\"> Throughput (Hot Gzipped)</h3>
                {_iframe_or_notice("throughput_hot_gz.html", "Throughput Hot Gzipped", available_files)}
                <h3 style=\"margin-top:20px;\"> Throughput (Hot BGZip)</h3>
                {_iframe_or_notice("throughput_hot_bgz.html", "Throughput Hot BGZip", available_files)}
                <h3 style=\"margin-top:20px;\"> Throughput (Cold Raw)</h3>
                {_iframe_or_notice("throughput_cold_raw.html", "Throughput Cold Raw", available_files)}
                <h3 style=\"margin-top:20px;\"> Throughput (Cold Gzipped)</h3>
                {_iframe_or_notice("throughput_cold_gz.html", "Throughput Cold Gzipped", available_files)}
                <h3 style=\"margin-top:20px;\"> Throughput (Cold BGZip)</h3>
                {_iframe_or_notice("throughput_cold_bgz.html", "Throughput Cold BGZip", available_files)}
            </div>

            <div id=\"tables\" class=\"section\">
                <h2> Benchmark Tables</h2>
                <h3>Fastest per size (Hot Raw)</h3>
                {_build_top_table_html(numeric_rows, cache="hot", compression="raw")}
                <h3 style=\"margin-top:20px;\">Fastest per size (Cold Raw)</h3>
                {_build_top_table_html(numeric_rows, cache="cold", compression="raw")}
                <h3 style=\"margin-top:20px;\">Full benchmark rows (JSON-derived)</h3>
                {_build_full_table_html(numeric_rows)}
                <h3 style=\"margin-top:20px;\">CSV preview (`benchmark_summary.csv`, first 200 rows)</h3>
                {_build_csv_table_html(plots_dir / "benchmark_summary.csv")}
            </div>

            <div id=\"resources\" class=\"section\">
                <h2>Additional Resources</h2>
                <h3>Data Files & Reports</h3>
                <ul>{data_files_html}</ul>
                <h3 style=\"margin-top: 16px;\">Standalone Charts</h3>
                <ul>{charts_html}</ul>
            </div>

            {generate_system_info_html(system_info)}
        </div>
        <footer>
            <p><strong>Benchmark Framework:</strong> <a href=\"https://github.com/UriNeri/biofaster\" target=\"_blank\" style=\"color:#9db4ff;\">biofaster</a></p>
            <p style=\"opacity:0.9;\">Built with hyperfine and lets-plot</p>
        </footer>
    </div>
</body>
</html>"""

    with open(output_path, "w") as file_handle:
        file_handle.write(html_content)

    print(f"✅ Generated {output_path}")


def main():
    results_dir = find_latest_results_dir()
    if results_dir is None:
        print("No benchmark_results found. Run benchmarks first.")
        return 1

    print(f"Using results from: {results_dir}")
    all_data, available_results = collect_results(results_dir)

    if not all_data:
        print("No benchmark JSON files parsed. Nothing to plot.")
        return 1

    style_map = build_tool_style_map(all_data)

    try:
        print("Generating mean execution time charts (hot/cold)...")
        plot_mean_times(all_data, style_map, cache_type="hot")
        plot_mean_times(all_data, style_map, cache_type="cold")
    except Exception:
        print("Failed to generate mean execution time charts")
        traceback.print_exc()

    try:
        print("Generating distributions...")
        plot_distributions(all_data, style_map)
    except Exception:
        print("Failed to generate distributions")
        traceback.print_exc()

    try:
        print("Generating raw/gz/bgz comparison...")
        compare_file_formats(all_data, style_map)
    except Exception:
        print("Failed to generate format comparison")
        traceback.print_exc()

    for cache in ("hot", "cold"):
        for fmt in ("raw", "gz", "bgz"):
            try:
                print(f"Generating scaling chart: {cache} {fmt}")
                plot_test_size_scaling(all_data, style_map, cache_type=cache, file_format=fmt)
            except Exception:
                pass

            try:
                print(f"Generating throughput chart: {cache} {fmt}")
                plot_throughput(all_data, available_results, style_map, cache_type=cache, file_format=fmt)
            except Exception:
                pass

    try:
        print("Regenerating plots/index.html...")
        generate_index_html(results_dir)
    except Exception:
        print("Failed to regenerate index.html")
        traceback.print_exc()

    print("Plot generation complete. See the plots/ directory.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
