"""Replay synthetic Golden Dataset artifacts offline and optionally report scores."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import math
import sys
from collections.abc import Sequence
from contextlib import suppress
from pathlib import Path
from statistics import mean
from typing import Any

BACKEND = Path(__file__).resolve().parents[1]
DEFAULT_DATASET = BACKEND / "tests/fixtures/eval_dataset/manifest.json"
CATEGORIES = {
    "pure_text",
    "dense_design",
    "multi_ref",
    "mastergo",
    "flow",
    "iteration",
    "visual_rsi",
    "sfs",
    "selection_doc",
    "deconstruct",
    "failure_case",
}
PROTOTYPES = CATEGORIES - {"sfs", "selection_doc", "deconstruct", "failure_case"}
DEFAULT_PRICING = {"input": 2.5, "cached_input": 0.25, "output": 15.0}
SCORES = (
    "first_round_deliverable",
    "visual_score",
    "action_coverage",
    "bbox_match_accuracy",
    "failure_classified",
    "cost_usd",
    "latency_ms",
)
Row = dict[str, Any]
Box = Sequence[float]


def verify_manifest(manifest: Row) -> None:
    """Check the snapshot contract before replaying any samples."""
    if manifest.get("schema_version") != "1.0":
        raise ValueError("Unsupported schema_version")
    meta = manifest.get("environment_meta", {})
    for key in (
        "cli_version",
        "model",
        "prompt_fingerprint",
        "scorer_version",
        "browser_font_env",
    ):
        if not meta.get(key):
            raise ValueError(f"Missing environment_meta.{key}")
    ids, categories = set(), set()
    for sample in manifest.get("samples", []):
        if not all(
            sample.get(k)
            for k in ("id", "category", "title", "input", "expected", "replay")
        ):
            raise ValueError("Incomplete sample")
        sid, category = sample["id"], sample["category"]
        if sid in ids or category not in CATEGORIES:
            raise ValueError(f"Duplicate id or invalid category: {sid}")
        ids.add(sid)
        categories.add(category)
        canonical = json.dumps(sample["input"], sort_keys=True, ensure_ascii=False)
        if hashlib.sha256(canonical.encode()).hexdigest() != sample.get("input_sha256"):
            raise ValueError(f"{sid}: input_sha256 mismatch")
        replay = sample["replay"]
        if not {"status", "latency_ms", "usage"} <= replay.keys():
            raise ValueError(f"{sid}: incomplete replay")
    if missing := CATEGORIES - categories:
        raise ValueError(f"Missing categories: {sorted(missing)}")


def compute_bbox_iou(box_a: Box, box_b: Box) -> float:
    """Compute intersection over union for [x, y, width, height] boxes."""
    x, y, w, h = box_a
    a, b, c, d = box_b
    if min(w, h, c, d) <= 0:
        return 0.0
    width = max(0, min(x + w, a + c) - max(x, a))
    height = max(0, min(y + h, b + d) - max(y, b))
    intersection = width * height
    return intersection / (w * h + c * d - intersection)


def score_deconstruct_bboxes(
    predicted: Sequence[Box], expected: Sequence[Box], iou_threshold: float = 0.5
) -> float:
    """Compute F1 with maximum one-to-one matching above the IoU threshold."""
    edges = [
        [
            i
            for i, target in enumerate(expected)
            if compute_bbox_iou(box, target) >= iou_threshold
        ]
        for box in predicted
    ]
    owners: dict[int, int] = {}

    def match(index: int, seen: set[int]) -> bool:
        for target in edges[index]:
            if target in seen:
                continue
            seen.add(target)
            if target not in owners or match(owners[target], seen):
                owners[target] = index
                return True
        return False

    for index in range(len(predicted)):
        match(index, set())
    count = len(predicted) + len(expected)
    return 2 * len(owners) / count if count else 1.0


def _cost(usage: Row | None, pricing: Row) -> float | None:
    """Price only complete measurements. Cached input is part of total input."""
    if not usage:
        return None
    incoming, cached, outgoing = (
        usage.get(k + "_tokens") for k in ("input", "cached_input", "output")
    )
    if (
        any(type(n) is not int or n < 0 for n in (incoming, cached, outgoing))
        or cached > incoming
    ):
        return None
    return (
        (incoming - cached) * pricing["input"]
        + cached * pricing["cached_input"]
        + outgoing * pricing["output"]
    ) / 1_000_000


def evaluate_sample(sample: Row, pricing: Row) -> Row:
    """Score applicable artifacts only. Missing required outputs fail their checks."""
    expected, replay = sample["expected"], sample["replay"]
    category = sample["category"]
    success = replay["status"] == "success"
    result = {key: sample[key] for key in ("id", "category", "title", "input_sha256")}
    result.update(dict.fromkeys(SCORES))
    result.update(
        status=replay["status"],
        latency_ms=replay["latency_ms"],
        cost_usd=_cost(replay.get("usage"), pricing),
        usage_reported=bool(replay.get("usage")),
    )
    if "visual_score_floor" in expected:
        result["visual_score"] = replay.get("visual_score", 0.0)
    if actions := set(expected.get("required_actions", [])):
        result["action_coverage"] = len(
            actions.intersection(replay.get("covered_actions", []))
        ) / len(actions)
    if category in PROTOTYPES:
        result["first_round_deliverable"] = (
            success
            and replay.get("html_valid") is True
            and set(expected["required_anchors"]).issubset(
                replay.get("anchors_present", [])
            )
            and (
                "visual_score_floor" not in expected
                or result["visual_score"] >= expected["visual_score_floor"]
            )
            and result["action_coverage"] in (None, 1.0)
        )
    if "required_sections" in expected:
        result["sections_complete"] = success and set(
            expected["required_sections"]
        ).issubset(replay.get("sections", []))
    if category == "deconstruct":
        result["bbox_match_accuracy"] = score_deconstruct_bboxes(
            replay.get("predicted_bboxes", []), expected["bboxes"]
        )
    if category == "failure_case":
        result["failure_classified"] = (
            replay["status"] == "failed"
            and replay.get("failure_category") == expected["failure_category"]
        )
    return result


def aggregate_results(sample_results: list[Row]) -> Row:
    """Average applicable scores and linearly interpolate sample percentiles."""

    def average(key: str, rows: list[Row] = sample_results) -> float | None:
        values = [float(row[key]) for row in rows if row.get(key) is not None]
        return mean(values) if values else None

    latencies = sorted(row["latency_ms"] for row in sample_results)

    def percentile(q: float) -> float | None:
        if not latencies:
            return None
        position = (len(latencies) - 1) * q
        lo = int(position)
        return latencies[lo] + (position - lo) * (
            latencies[math.ceil(position)] - latencies[lo]
        )

    prototypes = [row for row in sample_results if row["category"] in PROTOTYPES]
    return dict(
        total_samples=len(sample_results),
        categories_covered=len({row["category"] for row in sample_results}),
        first_round_deliverable_rate=average("first_round_deliverable"),
        mean_visual_score=average("visual_score"),
        mean_action_coverage=average("action_coverage"),
        mean_bbox_match_accuracy=average("bbox_match_accuracy"),
        failure_classification_rate=average("failure_classified"),
        latency_p50_ms=percentile(0.50),
        latency_p95_ms=percentile(0.95),
        mean_cost_per_prototype_usd=average("cost_usd", prototypes),
        usage_reported_count=sum(row["usage_reported"] for row in sample_results),
    )


def format_markdown_report(
    summary: Row, sample_results: list[Row], baseline_summary: Row | None = None
) -> str:
    """Render candidate metrics and signed candidate-minus-baseline deltas."""
    comparing = baseline_summary is not None
    lines = [
        "## Offline Golden Dataset",
        "",
        "| Metric | Value |" + (" Baseline | Delta |" if comparing else ""),
        "|---|---:|" + ("---:|---:|" if comparing else ""),
    ]

    def display(value: float | None) -> str:
        return "—" if value is None else f"{value:.8g}"

    for key, value in summary.items():
        line = f"| {key} | {display(value)} |"
        if baseline_summary is not None:
            before = baseline_summary.get(key)
            delta = "—" if before is None or value is None else f"{value - before:+.8g}"
            line += f" {display(before)} | {delta} |"
        lines.append(line)
    lines.extend(
        ["", "| Sample | Status | Latency (ms) | Cost (USD) |", "|---|---|---:|---:|"]
    )
    for row in sample_results:
        lines.append(
            f"| {row['id']} | {row['status']} | {row['latency_ms']} | {display(row['cost_usd'])} |"
        )
    return "\n".join(lines)


def push_results_to_langfuse(
    run_name: str,
    sample_results: list[Row],
    environment_meta: Row,
    telemetry_client: Any = None,
) -> None:
    """Use the harness run ID unchanged so its SDK adapter hashes it exactly once."""

    def submit(client: Any) -> None:
        if not client.enabled:
            return
        for row in sample_results:
            run_id = f"eval:{run_name}:{row['id']}"
            with suppress(Exception):
                client.record_trace(
                    run_id,
                    name="eval.replay",
                    task_kind=row["category"],
                    ok=row["status"] == "success",
                    duration_ms=row["latency_ms"],
                    metadata={
                        **environment_meta,
                        "dataset_run_name": run_name,
                        "sample_id": row["id"],
                        "input_sha256": row["input_sha256"],
                    },
                )
            for key in (*SCORES, "sections_complete"):
                if row.get(key) is not None:
                    with suppress(Exception):
                        client.record_score(run_id, name=key, value=row[key])

    async def publish() -> None:
        if str(BACKEND) not in sys.path:
            sys.path.insert(0, str(BACKEND))
        from app.harness.telemetry import telemetry

        telemetry.startup()
        try:
            submit(telemetry)
        finally:
            await telemetry.shutdown()

    try:
        if telemetry_client is None:
            asyncio.run(publish())
        else:
            submit(telemetry_client)
    except Exception:
        logging.warning("Telemetry unavailable. Offline results are unchanged.")


def main(argv: Sequence[str] | None = None) -> None:
    """Run the offline CLI without loading application settings unless publishing."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--mode", choices=["offline"], default="offline")
    parser.add_argument("--dataset-run-name", default="offline")
    parser.add_argument("--json-out", type=Path)
    parser.add_argument("--compare", type=Path)
    parser.add_argument("--push-langfuse", action="store_true")
    for key, default in DEFAULT_PRICING.items():
        parser.add_argument(
            f"--{key.replace('_', '-')}-cost-per-1m", type=float, default=default
        )
    args = parser.parse_args(argv)
    pricing = {key: getattr(args, key + "_cost_per_1m") for key in DEFAULT_PRICING}
    if not all(math.isfinite(price) and price >= 0 for price in pricing.values()):
        parser.error("Prices must be finite and nonnegative")
    manifest = json.loads(args.dataset.read_text(encoding="utf-8"))
    verify_manifest(manifest)
    results = [evaluate_sample(sample, pricing) for sample in manifest["samples"]]
    summary = aggregate_results(results)
    baseline = (
        json.loads(args.compare.read_text(encoding="utf-8"))["summary"]
        if args.compare
        else None
    )
    meta = manifest["environment_meta"]
    report = dict(
        dataset_run_name=args.dataset_run_name,
        environment_meta=meta,
        pricing=pricing,
        summary=summary,
        sample_results=results,
    )
    print(format_markdown_report(summary, results, baseline))
    if args.json_out:
        args.json_out.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
        )
    if args.push_langfuse:
        push_results_to_langfuse(args.dataset_run_name, results, meta)


if __name__ == "__main__":
    main()
