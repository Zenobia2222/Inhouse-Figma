import json

import pytest

from app.assembly_scoper import (
    build_source_template_js,
    extract_source_page_assets,
    scope_css_to_class,
)


def test_selectors_and_declarations():
    declarations = r'''--bg: radial-gradient(circle, #abc 1%, transparent 90%);
    background: url(./assets/abc.png), var(--bg); mix-blend-mode: screen;
    content: "a } , { \" "; /* } */ --data: { x: y; };
    mask: url(data:image/svg+xml,{a,b}); border-radius: 50%;'''
    css = (
        '/* { */ :root, html, body, body.theme-dark, html > body > .app {color:red}'
        'html.dark[data-kind="a b"] > body.active .title {color:blue}'
        '.btn, #app, [data-pf-id="body,a"], .card:is(.x,.y):hover, .pf-page-foo .x'
        '{' + declarations + '} * {box-sizing:border-box}'
    )
    result = scope_css_to_class(css, "pf-page-foo")
    assert '.pf-page-foo, .pf-page-foo, .pf-page-foo, .pf-page-foo.theme-dark, .pf-page-foo > .app' in result
    assert '.pf-page-foo .btn, .pf-page-foo #app, .pf-page-foo [data-pf-id="body,a"], .pf-page-foo .card:is(.x,.y):hover' in result
    assert '.pf-page-foo body' not in result
    assert '.pf-page-foo.dark[data-kind="a b"].active .title' in result
    assert '.pf-page-foo .pf-page-foo' not in result
    assert '.pf-page-foo * {box-sizing:border-box}' in result
    assert declarations in result


def test_at_rules():
    preamble = '@charset "UTF-8"; /* hi */ @import url("a;b.css");'
    opaque = '''@keyframes spin {0% {opacity:0} 100% {opacity:1}}
    @-webkit-keyframes spin {to {opacity:1}}
    @font-face { font-family: "a"; src: url(abc.woff); }'''
    groups = '@media (width > 0px) { @supports (display: flex) { @container foo { @layer a { .card { color:red } } } } }'
    result = scope_css_to_class(preamble + opaque + groups, "pf-page-foo")
    assert result.startswith(preamble)
    assert opaque in result
    assert groups.replace('.card', '.pf-page-foo .card') in result


def test_extraction_order_and_local_paths(tmp_path):
    root = tmp_path / "page"
    root.mkdir()
    (tmp_path / "private.css").write_text("leaked{}")
    (root / "a b.css").write_text("body{color:blue}")
    visual = '<svg viewBox="0 0 1 1"><path d="M0 0"/></svg>\r\n<b style="color:red">&amp;</b>'
    (root / "index.html").write_bytes((
        '<style>body{color:red}</style><link href="./a%20b.css?v=1" rel="stylesheet">'
        '<link href="%2e%2e/private.css" rel="stylesheet"><link rel="stylesheet" href="//host/a.css">'
        '<style>body{color:green}</style><body title=">">' + visual +
        '<div id="__pf_ve_root__"><div>debug</div></div><script src="views/app.js"></script></body>'
    ).encode())
    css, body = extract_source_page_assets(root, "foo")
    assert body == visual
    assert css.index("red") < css.index("blue") < css.index("green")
    assert "leaked" not in css
    script = build_source_template_js("foo", "中文</ScRiPt >")
    assert "</script" not in script.lower()
    assert json.loads(script.split(" = ")[-1].rstrip(";\n")) == "中文</ScRiPt >"


@pytest.mark.parametrize("frozen", [True, False])
def test_mount_and_bundle(tmp_path, monkeypatch, frozen):
    from app import storage, validator

    monkeypatch.setattr(storage.settings, "storage_nas_dir", str(tmp_path / "nas"))
    monkeypatch.setattr(storage.settings, "storage_work_dir", str(tmp_path / "work"))
    pages = []
    bodies = {}
    for slug, color in [("a", "red"), ("b", "blue")]:
        src = storage.get_nas_version_src_dir("u", "p", 1, slug)
        src.mkdir(parents=True)
        h = slug * 64
        storage.get_nas_element_image_path(h).write_bytes(b"png")
        bodies[slug] = f'<button class="btn" data-pf-id="go">时长</button><img src="./assets/{h}.png"><!-- </script> -->'
        (src / "index.html").write_text(
            '<link rel="stylesheet" href="main.css">'
            f'<style>.btn{{color:{color}}}</style><body>{bodies[slug]}<script>alert(1)</script></body>',
            encoding="utf-8",
        )
        (src / "main.css").write_text(f'body{{background:radial-gradient({color}, black)}}')
        pages.append(dict(page_id=slug, slug=slug, version_num=1))
    if frozen:
        snapshots, _ = storage.freeze_assembly_source_snapshots("u", "p", "session", pages)
        mounted, hashes = storage.mount_frozen_snapshots_to_workdir("u", "p", "out", snapshots)
    else:
        mounted, hashes = storage.prepare_flow_source_snapshot("u", "p", "out", pages)
    assert set(hashes) == {"a" * 64, "b" * 64}
    work = storage.get_project_workdir("u", "p", "out")
    links, scripts = [], []
    for entry in mounted:
        slug = entry["slug"]
        dest = work / entry["root_path"]
        assert entry["scoped_css_file"] == f"styles_{slug}.css"
        assert entry["source_template_js"] == f"views/{slug}_source.js"
        assert (dest / "body.html").read_text(encoding="utf-8") == bodies[slug]
        assert (dest / "scoped.css").read_bytes() == (work / entry["scoped_css_file"]).read_bytes()
        links.append(f'<link rel="stylesheet" href="styles_{slug}.css">')
        scripts.append(f'<script src="views/{slug}_source.js"></script>')
    html = '<head>' + ''.join(links) + '</head><body>' + ''.join(scripts) + '</body>'
    (work / "index.html").write_text(html)
    bundled, files = validator.bundle_local_workspace_html(html, work)
    assert len(files) == 4
    assert bundled.count("</script>") == 2
    assert "alert(1)" not in bundled
    for slug, color in [("a", "red"), ("b", "blue")]:
        assert f'.pf-page-{slug}{{background:radial-gradient({color}, black)}}' in bundled
        assert f'.pf-page-{slug} .btn{{color:{color}}}' in bundled
        assert f'./assets/{slug * 64}.png' in bundled
        assert build_source_template_js(slug, bodies[slug]) in bundled
