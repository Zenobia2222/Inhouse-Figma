"""Verify synthetic snapshots, replay metrics, CLI reports and Langfuse delivery."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from importlib import import_module
from pathlib import Path
from unittest.mock import Mock

import pytest

from app.config import settings
from app.harness.telemetry import HarnessTelemetry, trace_id_for_run
from scripts import run_langfuse_eval as runner


@pytest.fixture
def manifest():
    return json.loads(runner.DEFAULT_DATASET.read_text(encoding="utf-8"))


def test_sanitized_snapshots(manifest):
    runner.verify_manifest(manifest)
    assert len(runner.CATEGORIES) == 11
    assert {s["category"] for s in manifest["samples"]} == runner.CATEGORIES
    for sample in manifest["samples"]:
        snapshot = json.dumps(sample["input"], sort_keys=True, ensure_ascii=False)
        assert hashlib.sha256(snapshot.encode()).hexdigest() == sample["input_sha256"]
    assert not re.search(
        r"https?://|@|sk-|pk-lf-|bearer\s|password|secret|api[_-]?key|authorization|private key",
        json.dumps(manifest, ensure_ascii=False),
        re.I,
    )


@pytest.mark.parametrize("field", ["input", "input_sha256"])
def test_tampering(manifest, field):
    manifest["samples"][0][field] = "changed"
    with pytest.raises(ValueError, match="input_sha256"):
        runner.verify_manifest(manifest)


def test_missing_category(manifest):
    manifest["samples"] = [s for s in manifest["samples"] if s["category"] != "flow"]
    with pytest.raises(ValueError, match="flow"):
        runner.verify_manifest(manifest)


def test_bbox_assignment():
    a, b = [0, 0, 10, 10], [5, 0, 10, 10]
    assert runner.compute_bbox_iou(a, b) == pytest.approx(1 / 3)
    assert runner.compute_bbox_iou(a, [0, 0, 0, 0]) == 0
    score = runner.score_deconstruct_bboxes
    assert score([a, b], [a, b]) == 1
    assert score([a], [a, b]) == pytest.approx(2 / 3)
    assert score([a, a], [a]) == pytest.approx(2 / 3)
    assert score([a], [[10, 0, 5, 10]]) == 0
    assert score([[2, 0, 10, 10], a], [a, b]) == 1
    assert score([], []) == 1


def test_usage_and_percentiles(manifest):
    sample = next(s for s in manifest["samples"] if s["category"] == "pure_text")
    pricing = dict(input=2, cached_input=1, output=5)
    rows = []
    for ms, usage in [
        (100, dict(input_tokens=100, cached_input_tokens=60, output_tokens=10)),
        (300, None),
    ]:
        sample["replay"].update(latency_ms=ms, usage=usage)
        rows.append(runner.evaluate_sample(sample, pricing))
    assert rows[0]["cost_usd"] == pytest.approx(190 / 1_000_000)
    assert rows[1]["cost_usd"] is None
    summary = runner.aggregate_results(rows)
    assert summary["usage_reported_count"] == 1
    assert summary["mean_cost_per_prototype_usd"] == rows[0]["cost_usd"]
    assert summary["latency_p50_ms"] == 200
    assert summary["latency_p95_ms"] == 290
    assert runner.aggregate_results(rows[1:])["mean_cost_per_prototype_usd"] is None
    sample["replay"]["usage"] = {"input_tokens": 20}
    assert runner.evaluate_sample(sample, pricing)["cost_usd"] is None
    sample["replay"]["usage"].update(
        input_tokens=0, cached_input_tokens=0, output_tokens=0
    )
    assert runner.evaluate_sample(sample, pricing)["cost_usd"] == 0


def test_artifacts(manifest):
    samples = {s["category"]: s for s in manifest["samples"]}

    def score(category):
        return runner.evaluate_sample(samples[category], runner.DEFAULT_PRICING)

    assert score("flow")["action_coverage"] == pytest.approx(2 / 3)
    assert score("multi_ref")["first_round_deliverable"] is False
    assert score("pure_text")["first_round_deliverable"] is True
    samples["pure_text"]["replay"]["anchors_present"] = []
    assert score("pure_text")["first_round_deliverable"] is False
    assert score("sfs")["sections_complete"] is True
    assert score("failure_case")["failure_classified"] is True
    samples["failure_case"]["replay"]["failure_category"] = "timeout"
    assert score("failure_case")["failure_classified"] is False


def test_cli_reports(tmp_path):
    def run(name, *extra):
        path = tmp_path / f"{name}.json"
        proc = subprocess.run(
            [
                sys.executable,
                "scripts/run_langfuse_eval.py",
                "--mode",
                "offline",
                "--dataset-run-name",
                name,
                "--json-out",
                str(path),
                *extra,
            ],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            text=True,
            check=True,
        )
        assert "| Metric | Value |" in proc.stdout
        report = json.loads(path.read_text(encoding="utf-8"))
        assert report["dataset_run_name"] == name
        assert report["summary"]["categories_covered"] == 11
        assert any(row["cost_usd"] is None for row in report["sample_results"])
        return path, report, proc.stdout

    path, baseline, _ = run("baseline")
    _, candidate, output = run(
        "candidate", "--compare", str(path), "--output-cost-per-1m", "25"
    )
    metric = "mean_cost_per_prototype_usd"
    delta = candidate["summary"][metric] - baseline["summary"][metric]
    assert delta > 0
    assert "Baseline | Delta |" in output
    assert f"| {delta:+.8g} |" in output


def test_push_cli(manifest, monkeypatch):
    sdk = Mock()
    config = settings.model_copy(
        update=dict(
            langfuse_enabled=True,
            langfuse_host="http://localhost",
            langfuse_public_key="public-test",
            langfuse_secret_key="private-test",
            langfuse_queue_maxsize=128,
            langfuse_flush_timeout_seconds=3,
        )
    )
    client = HarnessTelemetry(config, client_factory=lambda **kwargs: sdk)
    monkeypatch.setattr(import_module("app.harness.telemetry"), "telemetry", client)
    runner.main(["--push-langfuse", "--dataset-run-name", "unit"])
    traces = {
        call.kwargs["trace_context"]["trace_id"]
        for call in sdk.start_observation.call_args_list
    }
    assert traces == {
        trace_id_for_run("eval:unit:" + sample["id"]) for sample in manifest["samples"]
    }
    scores = {
        (call.kwargs["trace_id"], call.kwargs["name"]): call.kwargs["value"]
        for call in sdk.create_score.call_args_list
    }
    assert {key[0] for key in scores} == traces
    assert (
        scores[trace_id_for_run("eval:unit:failure_case-01"), "failure_classified"] == 1
    )
    assert (trace_id_for_run("eval:unit:selection_doc-01"), "cost_usd") not in scores
    sdk.shutdown.assert_called_once()


def test_fail_open(manifest):
    rows = [
        runner.evaluate_sample(s, runner.DEFAULT_PRICING) for s in manifest["samples"]
    ]
    client = Mock(enabled=False)
    runner.push_results_to_langfuse("unit", rows, {}, client)
    client.record_trace.assert_not_called()
    client.record_score.assert_not_called()
    client.enabled = True
    client.record_trace.side_effect = ConnectionError
    client.record_score.side_effect = TimeoutError
    runner.push_results_to_langfuse("unit", rows, {}, client)
    assert client.record_trace.call_count == len(rows)
    assert client.record_score.call_count >= len(rows)
