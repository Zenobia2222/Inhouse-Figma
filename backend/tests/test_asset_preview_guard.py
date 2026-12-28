from __future__ import annotations

import base64
from pathlib import Path

from fastapi.testclient import TestClient

import app.main as main_mod
from app.runners.base import AgentRunContext
from app.harness import build_generation_prompt
from app.validator import build_preview_html, normalize_asset_paths, validate_html_artifact

_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def test_normalize_asset_paths_leading_slashes():
    h1 = "a" * 64
    h2 = "b" * 64
    h3 = "c" * 64
    h4 = "d" * 64
    raw = (
        f'<img src="/assets/{h1}.png">'
        f'<img src="/./assets/{h2}.png">'
        f'<img src="/.context/elements/{h3}.png">'
        f'<img src=".context/elements/{h4}.svg">'
    )
    normalized, hashes = normalize_asset_paths(raw)

    assert f'src="./assets/{h1}.png"' in normalized
    assert f'src="./assets/{h2}.png"' in normalized
    assert f'src="./assets/{h3}.png"' in normalized
    assert f'src="./assets/{h4}.svg"' in normalized
    assert "/./assets/" not in normalized
    assert '"/assets/' not in normalized
    assert hashes == [h1, h2, h3, h4]


def test_build_preview_html_leading_slash_and_legacy_data_uri(tmp_path: Path):
    h1 = "e" * 64
    png_file = tmp_path / f"{h1}.png"
    png_file.write_bytes(_TINY_PNG)

    raw_html = (
        "<!DOCTYPE html><html><body>"
        f'<img id="i1" src="/assets/{h1}.png">'
        f'<img id="i2" src="/./assets/{h1}.png">'
        '<img id="i3" src="/data:image/png;base64,QUFBQQ==">'
        "<div style=\"background-image: url('/data:image/png;base64,QkJCQg==')\">内容文本足够长</div>"
        "</body></html>"
    )
    preview = build_preview_html(
        raw_html,
        asset_resolver=lambda h: png_file if h == h1 else (tmp_path / "missing.png"),
    )

    expected_b64 = base64.b64encode(_TINY_PNG).decode("ascii")
    assert f'id="i1" src="data:image/png;base64,{expected_b64}"' in preview
    assert f'id="i2" src="data:image/png;base64,{expected_b64}"' in preview
    assert 'id="i3" src="data:image/png;base64,QUFBQQ=="' in preview
    assert "url('data:image/png;base64,QkJCQg==')" in preview
    assert "/data:image/" not in preview


def test_validate_html_artifact_blocks_context_references_and_allows_valid_assets(tmp_path: Path):
    h_ok = "f" * 64
    ok_png = tmp_path / f"{h_ok}.png"
    ok_png.write_bytes(_TINY_PNG)
    resolver = lambda h: ok_png if h == h_ok else (tmp_path / f"{h}.png")

    bad_img = (
        "<!DOCTYPE html><html><body>"
        "<h1>医疗工作站主界面原型标题</h1>"
        '<img src=".context/elements/reference_design.png" alt="ref">'
        "</body></html>"
    )
    res_bad_img = validate_html_artifact(bad_img, asset_resolver=resolver)
    assert not res_bad_img.ok
    assert any("检测到禁止引用的内部工作区路径（.context/...）" in err for err in res_bad_img.errors)

    bad_css = (
        "<!DOCTYPE html><html><head>"
        "<style>.hero { background: url('/.context/elements/ref_02.png'); }</style>"
        "</head><body><h1>医疗工作站主界面原型标题</h1></body></html>"
    )
    res_bad_css = validate_html_artifact(bad_css, asset_resolver=resolver)
    assert not res_bad_css.ok
    assert any("检测到禁止引用的内部工作区路径（.context/...）" in err for err in res_bad_css.errors)

    good_html = (
        "<!DOCTYPE html><html><body>"
        "<h1>医疗工作站主界面原型标题</h1>"
        f'<img src="./assets/{h_ok}.png" alt="ok">'
        f'<img src="/.context/elements/{h_ok}.png" alt="normalized">'
        "</body></html>"
    )
    res_good = validate_html_artifact(good_html, asset_resolver=resolver)
    assert res_good.ok, res_good.errors
    assert res_good.referenced_hashes == [h_ok]
    assert f'src="./assets/{h_ok}.png"' in res_good.normalized_html


def test_serve_spa_guards_long_data_uri_context_static_404_and_spa_route(tmp_path: Path, monkeypatch):
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    (dist_dir / "index.html").write_text("<!DOCTYPE html><html><body>SPA_INDEX_SHELL</body></html>", encoding="utf-8")
    (dist_dir / "favicon.ico").write_bytes(b"ICO")
    monkeypatch.setattr(main_mod, "_dist_dir", dist_dir)

    client = TestClient(main_mod.app)

    # 1. Oversized /data:image/png;base64,... (>300 chars) -> 404 (never Errno 36 500)
    r_data = client.get("/data:image/png;base64," + ("A" * 420))
    assert r_data.status_code == 404

    # 2. /.context/elements/reference_design.png -> 404 (never 200 index.html)
    r_ctx = client.get("/.context/elements/reference_design.png")
    assert r_ctx.status_code == 404

    # 3. Missing static file extension -> 404 (never 200 index.html)
    r_missing = client.get("/missing-image.png")
    assert r_missing.status_code == 404

    # 4. Existing static file in dist -> 200
    r_fav = client.get("/favicon.ico")
    assert r_fav.status_code == 200

    # 5. Normal SPA client route -> 200 index.html
    r_spa = client.get("/projects/123")
    assert r_spa.status_code == 200
    assert "SPA_INDEX_SHELL" in r_spa.text


def test_harness_prompt_forbids_embedding_reference_design_paths(tmp_path: Path):
    ctx = AgentRunContext(
        run_id="run_test",
        project_id="prj_test",
        user_ldap="zhangsan",
        project_dir=tmp_path,
        prompt="1:1 还原设计稿",
        session_id=None,
        baseline_version=0,
        pending_revert_note=None,
        model_name="claude-sonnet-4-6",
        gateway_base_url="http://localhost:3000/v1",
        api_key="sk-test",
        allowed_tools="Read,Write,Edit,Glob,Grep",
        max_tokens=16000,
        timeout_seconds=300,
        user_home_dir=tmp_path,
        elements_manifest={
            "reference_image_path": ".context/elements/reference_design.png",
            "elements": [],
        },
    )
    prompt = build_generation_prompt(ctx)
    assert "仅供 `Read` 工具视觉参考，严禁作为 `<img src>` 或 CSS `url()` 嵌入 HTML" in prompt
