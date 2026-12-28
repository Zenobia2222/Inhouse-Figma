"""Exercise the deterministic pipeline and an offline Codex process tree."""

from __future__ import annotations

import asyncio
import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

from app import deconstruct as dc
from app import deconstruct_codex as codex
from app.matching import (
    asset_discovery,
    catalog_rank,
    layered_assets,
    source_match,
    sparse_binding,
    texture_geometry,
)


def png(w=200, h=100):
    out = io.BytesIO()
    Image.new("RGB", (w, h), "navy").save(out, "PNG")
    return out.getvalue()


def payload(items, space="source_pixels", w=200, h=100):
    return dict(coordinate_space=space, width=w, height=h, items=items)


def test_spaces():
    image = png(3136, 1568)
    scaled, w, h = dc.prepare_vision_image(image, 3136, 1568)
    assert Image.open(io.BytesIO(scaled)).size == (w, h) == (1568, 784)
    catalog = dc.prepare_catalog(image, None)
    for space, size in (("source_pixels", (3136, 1568)), ("vision_pixels", (w, h))):
        bbox = dc.map_source_bbox([784, 392, 1568, 784], 3136, 1568, *size)
        data = payload([{"bbox": bbox}], space, *size)
        items, _ = dc.process_deconstruction(image, data, catalog, vision_size=(w, h))
        assert items[0]["rect"] == dict(x=784, y=392, w=784, h=392)
        assert items[0]["bbox_rel"] == dict.fromkeys(
            ("x_pct", "y_pct", "w_pct", "h_pct"), 25
        )
    assert dc.map_source_bbox([-1, 0, 500, 200], 200, 100, 200, 100) == [0, 0, 200, 100]


@pytest.mark.parametrize(
    "bad",
    [
        payload([], "normalized"),
        {"items": []},
        payload([], w=199),
        payload([], "vision_pixels"),
        payload([{"rect": {}}]),
        payload([{"bbox": [1, 2, 50, 90], "coordinate_space": "vision_pixels"}]),
        payload([{"bbox": [50, 0, 1, 45]}]),
        payload([{"bbox": [0, 0, True, 45]}]),
    ],
)
def test_invalid_space_or_box(bad):
    with pytest.raises(ValueError):
        dc.process_deconstruction(png(), bad, dc.prepare_catalog(png(), None))


def test_catalog_limit_and_empty(monkeypatch):
    def rank(image, active):
        assert len(active) == 240 and active[0]["id"] == "0"
        return active

    monkeypatch.setattr(catalog_rank, "shortlist", rank)
    catalog = dc.prepare_catalog(
        png(),
        [{"is_deleted": True, "id": "old"}] + [{"id": str(i)} for i in range(250)],
    )
    assert len(catalog.entries) == len(catalog.kinds) == 60
    assert dc.process_deconstruction(png(), payload([]), catalog)[0] == []


def test_seven_steps_and_binding_recheck(tmp_path, monkeypatch):
    asset = tmp_path / "asset.png"
    asset.write_bytes(png())
    monkeypatch.setattr(dc, "get_nas_element_image_path", lambda digest: asset)
    monkeypatch.setattr(
        dc, "get_nas_element_image_variant_path", lambda digest, variant: asset
    )
    catalog = dc.prepare_catalog(
        png(),
        [
            {"id": "valid", "element_kind": "texture", "image_hash": "a" * 64},
            {"id": "deleted", "is_deleted": True},
        ],
    )
    steps = []

    def refine(ref, image, rect):
        steps.append("refine")
        return rect, False

    def snap(image, *box):
        steps.append("snap")
        return box

    def photo(ref, rect):
        steps.append("photo")
        return rect

    def supplement(ref, items, assets, limit):
        assert all(it["matched_element_id"] is None for it in items)
        steps.append("supplement")

    def layers(ref, items, assets, limit):
        steps.append("layers")
        items[0]["matched_element_id"] = "deleted"

    monkeypatch.setattr(texture_geometry, "refine_texture", refine)
    monkeypatch.setattr(dc, "snap_texture_crop_bbox", snap)
    monkeypatch.setattr(texture_geometry, "snap_photo", photo)
    monkeypatch.setattr(asset_discovery, "supplement", supplement)
    monkeypatch.setattr(
        source_match, "correct_bindings", lambda *args: steps.append("correct")
    )
    monkeypatch.setattr(
        sparse_binding, "partial_bindings", lambda *args: steps.append("partial")
    )
    monkeypatch.setattr(layered_assets, "supplement_layers", layers)
    data = payload(
        [
            {"bbox": [i * 50, 0, i * 50 + 40, 40], "matched_element_id": cid}
            for i, cid in enumerate(("valid", "deleted", "fake"))
        ]
    )
    items, _ = dc.process_deconstruction(png(), data, catalog)
    assert steps == [
        "refine",
        "snap",
        "photo",
        "supplement",
        "correct",
        "partial",
        "layers",
    ]
    assert len(items) == 3 and all(it["matched_element_id"] is None for it in items)


def test_crop_script(tmp_path):
    root = tmp_path / "work"
    root.mkdir()
    codex._prepare_workspace(
        root, png(), dc.prepare_catalog(png(), None), 200, 100, "", 40
    )

    def crop(name, bbox="1,2,31,22"):
        return subprocess.run(
            [sys.executable, "-I", "tools/crop.py", "--bbox", bbox, "--out", name],
            cwd=root,
            env={"PATH": ""},
            capture_output=True,
            timeout=10,
        )

    scratch = root / "scratch"
    assert crop("scratch/test.png").returncode == 0
    with Image.open(scratch / "test.png") as img:
        assert img.size == (30, 20)
    assert crop("../escape.png").returncode and not (tmp_path / "escape.png").exists()
    assert (
        crop("scratch/../escape.png").returncode and not (root / "escape.png").exists()
    )
    assert crop("scratch/out.png", "0,0,201,100").returncode
    link = scratch / "link.png"
    link.symlink_to(tmp_path / "escape.png")
    assert (
        crop("scratch/link.png").returncode and not (tmp_path / "escape.png").exists()
    )
    link.unlink()
    scratch.rename(root / "old")
    scratch.symlink_to(tmp_path)
    assert (
        crop("scratch/escape.png").returncode and not (tmp_path / "escape.png").exists()
    )
    scratch.unlink()
    (root / "old").rename(scratch)
    with (scratch / "large").open("wb") as f:
        f.truncate(32 * 1024 * 1024)
    assert b"byte limit" in crop("scratch/over.png").stderr
    (scratch / "large").unlink()
    for i in range(39):
        assert crop(f"scratch/p{i}.png").returncode == 0
    (scratch / "test.png").unlink()
    over = crop("scratch/extra.png")
    assert over.returncode and b"count limit" in over.stderr


STUB = r"""
import os, json, signal, subprocess, sys, time
from pathlib import Path
base = Path(__file__).parent
mode = (base/"mode").read_text()
prompt = sys.stdin.read()
home = Path(os.environ["CODEX_HOME"])
assert os.environ["OPENAI_API_KEY"] == "turn-key"
assert not any("host-secret" in v for v in os.environ.values())
assert "turn-key" not in prompt
assert "workspace-write" in (home/"config.toml").read_text()
schema = Path(sys.argv[sys.argv.index("--output-schema")+1])
assert json.loads(schema.read_text())["properties"]["coordinate_space"]["enum"] == ["source_pixels"]
for path in [*Path("input").iterdir(), Path("tools/crop.py"),schema]:
    assert path.stat().st_mode & 0o777 == 0o444
def emit(kind,**kw):
    print(json.dumps(dict(type=kind,**kw)),flush=True)
pids = []
if mode in ("budget","cancel","timeout"):
    child = subprocess.Popen([sys.executable,"-c","import time; time.sleep(60)"])
    def reap(*args):
        child.wait()
        sys.exit(0)
    signal.signal(signal.SIGTERM,reap)
    pids = [os.getpid(), child.pid]
(base/"capture").write_text(json.dumps(dict(prompt=prompt,argv=sys.argv,root=str(Path.cwd()),home=str(home),pids=pids)))
emit("thread.started",thread_id="stub")
tool = dict(type="command_execution",id="first")
emit("item.started",item=tool)
emit("item.completed",item=tool)
if mode=="budget":
    emit("item.started",item=dict(type="command_execution",id="second"))
if pids:
    time.sleep(60)
result = dict(coordinate_space="source_pixels",width=200,height=100,items=[])
if mode=="success":
    assert json.loads(Path("input/catalog.json").read_text())[0]["ref_index"] == 1
    subprocess.run([sys.executable,"-I","tools/crop.py","--bbox","0,0,50,50","--out","scratch/check.png"],check=True)
    Path("result.json").write_text(json.dumps(dict(result,items=[dict(bbox=[0,0,50,50],matched_element_id="fake")])))
elif mode=="invalid":
    Path("result.json").write_text("not json")
elif mode=="symlink":
    Path("result.json").symlink_to(base/"mode")
emit("item.completed",item=dict(type="agent_message",text=json.dumps(result)))
emit("turn.completed",usage=dict(input_tokens=12,output_tokens=3))
"""


@pytest.fixture
def cli(tmp_path, monkeypatch):
    binary = tmp_path / "codex"
    binary.write_text("#!" + sys.executable + "\n" + STUB)
    binary.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    for key in (
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "LANGFUSE_SECRET_KEY",
        "DATABASE_URL",
        "JWT_SECRET",
    ):
        monkeypatch.setenv(key, "host-secret")

    def run(mode, **kwargs):
        (tmp_path / "mode").write_text(mode)
        return codex.extract_components_via_codex(
            png(), 200, 100, "turn-key", "https://example.invalid", "stub", **kwargs
        )

    return run


def check_clean(tmp_path):
    capture = json.loads((tmp_path / "capture").read_text())
    assert not Path(capture["root"]).exists()
    assert not Path(capture["home"]).exists()
    for pid in capture["pids"]:
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
    return capture


@pytest.mark.asyncio
async def test_success(cli, tmp_path, monkeypatch):
    thumb = tmp_path / "thumb.png"
    thumb.write_bytes(png())
    monkeypatch.setattr(
        dc, "get_nas_element_image_variant_path", lambda digest, variant: thumb
    )
    events = []

    async def progress(event):
        events.append(event.raw_type)

    records = []

    def record(run_id, **kwargs):
        records.append((run_id, kwargs))
        raise RuntimeError("offline")

    monkeypatch.setattr(codex.telemetry, "record_generation", record)
    result = await cli(
        "success",
        catalog_elements=[{"id": "ok", "image_hash": "thumb"}],
        on_event=progress,
        run_id="job",
        max_tool_calls=1,
    )
    assert result.failure_category == "none" and result.raw_count == 1
    assert result.items[0]["matched_element_id"] is None
    assert result.tool_calls == 1 and result.usage.input_tokens == 12
    assert records[0][0] == "job" and "turn-key" not in repr(records)
    assert "item.started" in events and events[-1] == "turn.completed"
    capture = check_clean(tmp_path)
    assert all(
        word in capture["prompt"]
        for word in (sys.executable, "view_image", "200×100", "input/catalog.png")
    )
    args = capture["argv"]
    assert "--ephemeral" in args
    assert [
        str(Path(args[i + 1]).relative_to(capture["root"]))
        for i, arg in enumerate(args)
        if arg == "-i"
    ] == ["input/design.png", "input/catalog.png"]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["invalid", "symlink", "fallback"])
async def test_result_selection(cli, tmp_path, mode):
    result = await cli(mode)
    assert result.failure_category == (
        "none" if mode == "fallback" else "invalid_output"
    )
    assert result.items == []
    check_clean(tmp_path)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["budget", "timeout", "cancel"])
async def test_stop(cli, tmp_path, mode):
    ready = asyncio.Event()

    async def progress(event):
        ready.set()

    task = asyncio.create_task(
        cli(
            mode,
            on_event=progress,
            max_tool_calls=1,
            timeout_seconds=1 if mode == "timeout" else 10,
        )
    )
    await asyncio.wait_for(ready.wait(), 5)
    if mode == "cancel":
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        result = await asyncio.wait_for(task, 5)
        assert result.failure_category == (
            "tool_budget_exceeded" if mode == "budget" else "timeout"
        )
        assert result.error_message
    check_clean(tmp_path)
