"""Assembly migrations, immutable inputs and real offline frame behavior."""

from __future__ import annotations

import base64
import io
import json
import re
import zipfile
from pathlib import Path

import pytest
from PIL import Image
from playwright.sync_api import expect, sync_playwright
from pydantic import ValidationError
from sqlalchemy import inspect
from sqlalchemy.ext.asyncio import async_sessionmaker

from app import database, storage
from app.schemas import (
    AssemblyFlowSpec,
    AssemblySourceSnapshot,
    validate_flow_spec_against_snapshots,
)
from app.services.assembly_host import (
    build_assembly_host_html,
    persist_assembly_version_src,
    render_frozen_source_preview,
)
from app.validator import (
    OFFLINE_CSP_META,
    build_offline_export_package,
    build_preview_html,
)
from app.visual_rsi import discover_chromium_executable

HASH = "a" * 64


@pytest.mark.asyncio
async def test_migrations(tmp_path, monkeypatch):
    engine = database.create_engine_from_url(
        f"sqlite+aiosqlite:///{(tmp_path / 'legacy.db').as_posix()}"
    )
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(database, "async_session_factory", async_sessionmaker(engine))
    try:
        async with engine.begin() as conn:
            for table in ("runs", "project_pages"):
                await conn.exec_driver_sql(
                    f"CREATE TABLE {table} (id TEXT PRIMARY KEY)"
                )
                await conn.exec_driver_sql(f"INSERT INTO {table} VALUES ('old')")
        await database.init_db()
        await database.init_db()
        async with engine.connect() as conn:
            tables = await conn.run_sync(lambda c: inspect(c).get_table_names())
            assert {"assembly_sessions", "assembly_messages", "assembly_plans"} <= set(
                tables
            )
            assert (
                await conn.exec_driver_sql("SELECT origin_kind FROM project_pages")
            ).scalar() == "manual"
            assert (
                await conn.exec_driver_sql("SELECT run_kind,assembly_plan_id FROM runs")
            ).one() == ("prototype", None)
            indexes = await conn.run_sync(lambda c: inspect(c).get_indexes("runs"))
            assert "ix_runs_assembly_plan_id" in {i["name"] for i in indexes}
    finally:
        await engine.dispose()


def test_freeze_uuid_snapshot():
    args = ("alice", "project")
    root = storage.get_nas_project_versions_dir(*args, "page") / "v2_1234567890abcdef"
    entry = root / "nested" / "home.html"
    entry.parent.mkdir(parents=True, exist_ok=True)
    raw = '<script>const title="中文";</script>\r\n<button>忽略</button>'.encode()
    entry.write_bytes(raw)
    src = root / "src"
    src.mkdir(exist_ok=True)
    (src / "index.html").write_bytes(b"source")
    (src / "app.js").write_text(f'const image="assets/{HASH}.png"')
    source = dict(
        page_id="page",
        name="首页",
        slug="home",
        version_num=2,
        version_id="vid",
        nas_path=str(entry),
        referenced_hashes=[],
    )
    freeze = storage.freeze_assembly_source_snapshots
    assert freeze(*args, "session", []) == ([], "")
    with pytest.raises(ValueError):
        freeze(*args, "session", [source] * 9)
    with pytest.raises(FileNotFoundError):
        freeze(*args, "session", [source])
    Image.new("RGB", (2, 2)).save(storage.get_nas_element_image_path(HASH))
    (snapshot,), fingerprint = freeze(*args, "session", [source])
    assert fingerprint == freeze(*args, "session", [source])[1]
    assert "nas_path" not in AssemblySourceSnapshot(**snapshot).model_dump()
    assert snapshot["asset_hashes"] == [HASH]
    frozen = Path(snapshot["snapshot_dir"])
    assert (frozen / "published.html").read_bytes() == raw
    assert (frozen / "src/index.html").read_bytes() == b"source"
    drift = storage.check_source_snapshot_drift
    params = (*args, snapshot, 2, "vid", str(entry))
    assert not drift(*params)
    assert drift(*params, current_is_deleted=True)
    assert drift(*args, snapshot, 3, "vid", str(entry))
    assert drift(*args, snapshot, 2, "replacement", str(entry))
    entry.write_bytes(b"modified")
    assert drift(*params)
    entry.write_bytes(raw)
    (src / "index.html").write_bytes(b"changed")
    assert drift(*params)
    (src / "index.html").write_bytes(b"source")
    entry.unlink()
    assert drift(*params)
    assert "中文" in render_frozen_source_preview(
        frozen, storage.get_nas_element_image_path
    )


def transition(key, source, text, *actions):
    return {
        "id": key,
        "from": source,
        "trigger": {"text": text},
        "actions": list(actions),
    }


@pytest.fixture
def assembly(tmp_path):
    png = tmp_path / "asset.png"
    Image.new("RGB", (4, 4), "red").save(png)
    first = (
        """<!doctype html><html><head><style>body{background:radial-gradient(#182030,#101010);color:white}
    footer{position:fixed;bottom:0}</style><script>
    window.__LEGACY_POPUP__=false;
    window.addEventListener('click',e=>{window.__LEGACY_POPUP__=true;e.stopPropagation()},true);
    </script></head><body><button><span>忽略</span></button><button>关闭</button>
    <script>const card=document.createElement('footer');card.textContent='动态卡片';document.body.append(card)</script>
    """
        + f'<img src="./assets/{HASH}.png"></body></html>'
    )
    second = (
        """<!doctype html><html><head><style>body{background:linear-gradient(blue,purple)}</style></head>
    <body><button>忽略</button><span id="badge">异常</span><button>查看</button><button>返回</button>
    <script>window.initialWidth=document.body.getBoundingClientRect().width</script>
    """
        + f'<img src="/assets/{HASH}.png"></body></html>'
    )
    snapshots = []
    for key, raw in [("a", first), ("b", second)]:
        folder = tmp_path / key
        folder.mkdir()
        (folder / "published.html").write_bytes(raw.encode())
        snapshots.append(
            dict(source_instance_id=key, snapshot_dir=str(folder), asset_hashes=[HASH])
        )
    flow = dict(
        title="测试</script>",
        entry="a",
        transitions=[
            transition(
                "go",
                "a",
                "忽略",
                dict(type="setState", key="ok", value=True),
                dict(type="navigate", target="b"),
                dict(
                    type="patchTarget",
                    target="b",
                    locator=dict(selector="#badge"),
                    text="正常",
                ),
            ),
            dict(
                transition("open", "b", "查看", dict(type="openOverlay", target="a")),
                when=dict(state_key="ok", equals=True),
            ),
            transition("close", "a", "关闭", dict(type="closeOverlay")),
            transition("back", "b", "返回", dict(type="back")),
        ],
    )
    return flow, snapshots, png


def test_schema(assembly):
    flow, snapshots, _ = assembly
    validate_flow_spec_against_snapshots(AssemblyFlowSpec(**flow), snapshots)
    for invalid in [
        dict(flow, entry="wrong"),
        dict(flow, transitions=[dict(flow["transitions"][0], **{"from": "wrong"})]),
    ]:
        with pytest.raises(ValueError, match="source_instance_id"):
            validate_flow_spec_against_snapshots(AssemblyFlowSpec(**invalid), snapshots)
    step = flow["transitions"][0]
    for action in [
        dict(type="eval"),
        dict(type="patchTarget", target="a", locator={}, text="ok"),
        dict(type="patchTarget", target="a", locator=dict(text="x")),
        dict(
            type="patchTarget",
            target="a",
            locator=dict(text="x"),
            text="ok",
            innerHTML="x",
        ),
    ]:
        step["actions"] = [action]
        with pytest.raises(ValidationError):
            AssemblyFlowSpec(**flow)
    step["actions"] = [dict(type="navigate", target="unknown")]
    with pytest.raises(ValueError, match="source_instance_id"):
        validate_flow_spec_against_snapshots(AssemblyFlowSpec(**flow), snapshots)
    step["trigger"] = {}
    with pytest.raises(ValidationError):
        AssemblyFlowSpec(**flow)


def test_preview_export_and_sources(assembly, tmp_path):
    flow, snapshots, png = assembly
    host, refs = build_assembly_host_html(flow, snapshots, lambda _: png)
    assert refs == [HASH]
    assert host.count(base64.b64encode(png.read_bytes()).decode()) == 1
    assert build_preview_html(host, refs, lambda _: png) == host
    pool = json.loads(
        host.split("const documents = ", 1)[1].split(";\nconst flow", 1)[0]
    )
    target = tmp_path / "src"
    persist_assembly_version_src(target, flow, snapshots, host)
    assert (target / "index.html").read_bytes() == host.encode()
    assert (
        json.loads((target / "assembly_manifest.json").read_bytes())[
            "referenced_hashes"
        ]
        == refs
    )
    assert AssemblyFlowSpec.model_validate_json(
        (target / "assembly_flow.json").read_bytes()
    ) == AssemblyFlowSpec(**flow)
    for doc, snapshot in zip(pool, snapshots):
        directory = Path(snapshot["snapshot_dir"])
        preview = render_frozen_source_preview(directory, lambda _: png)
        pattern = r'data-pf-id="([^"]+)"'
        assert re.findall(pattern, preview) == re.findall(pattern, doc["html"]) != []
        assert (target / "pages" / (doc["instanceId"] + ".html")).read_bytes() == (
            directory / "published.html"
        ).read_bytes()
    package, *_ = build_offline_export_package(host, "demo", 1, refs, lambda _: png)
    with zipfile.ZipFile(io.BytesIO(package)) as archive:
        assert archive.namelist() == ["index.html"]
        assert OFFLINE_CSP_META in archive.read("index.html").decode()


def test_offline_browser(assembly, tmp_path):
    flow, snapshots, png = assembly
    flow["transitions"].append(
        {
            "id": "watch",
            "from": "a",
            "trigger": {"text": "关闭", "policy": "observe", "event": "change"},
            "actions": [
                dict(
                    type="patchTarget",
                    target="a",
                    locator=dict(component_name="late"),
                    text="补丁",
                )
            ],
        }
    )
    host, _ = build_assembly_host_html(
        flow, snapshots, lambda _: png, include_offline_csp=True
    )
    tmp_html = tmp_path / "offline.html"
    tmp_html.write_bytes(host.encode())
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=discover_chromium_executable())
        page = browser.new_page(offline=True)
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(tmp_html.as_uri())
        one, two = (page.locator(f'[data-instance-id="{key}"]') for key in ("a", "b"))
        a, b = (layer.frame_locator("iframe") for layer in (one, two))
        expect(one).to_be_visible()
        expect(two).to_be_hidden()
        expect(a.locator("footer")).to_have_text("动态卡片")
        assert b.locator("body").evaluate("el=>window.initialWidth") > 0
        for frame, gradient in [(a, "radial-gradient"), (b, "linear-gradient")]:
            assert gradient in frame.locator("body").evaluate(
                "el=>getComputedStyle(el).backgroundImage"
            )
            assert frame.locator("img").evaluate(
                "img=>img.complete && img.naturalWidth>0"
            )
        a.get_by_text("忽略").click()
        expect(two).to_be_visible()
        expect(one).to_be_hidden()
        assert a.locator("body").evaluate("el=>window.__LEGACY_POPUP__") is False
        expect(b.locator("#badge")).to_have_text("正常")
        b.get_by_text("查看").click()
        expect(one).to_have_css("z-index", "20")
        expect(two).to_be_visible()
        a.get_by_text("关闭").click()
        expect(one).to_be_hidden()
        b.get_by_text("查看").click()
        one.click(position={"x": 2, "y": 2})
        expect(one).to_be_hidden()
        b.get_by_text("返回").click()
        expect(one).to_be_visible()
        expect(two).to_be_hidden()
        a.get_by_text("关闭").dispatch_event("change")
        a.locator("body").evaluate("""body => {
          const el = document.createElement('div');
          el.dataset.pfComponent = 'late';
          body.append(el);
        }""")
        expect(a.locator('[data-pf-component="late"]')).to_have_text("补丁")
        assert not errors
        browser.close()
