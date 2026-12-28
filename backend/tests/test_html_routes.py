from __future__ import annotations

import hashlib
import json
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from app.database import async_session_factory, init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models import ProjectVersion
from app.storage import get_nas_version_root  # noqa: E402


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def source_folder(tmp_path: Path) -> Path:
    src = tmp_path / "demo"
    (src / "css").mkdir(parents=True)
    (src / "css/a.css").write_text("body{color:#123}", encoding="utf-8")
    (src / "index.html").write_text('<link href="css/a.css"><p>原型</p>', encoding="utf-8")
    return src


async def _client() -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://testserver")


async def _login(client: httpx.AsyncClient, user: str = "zhangsan") -> None:
    resp = await client.post("/api/auth/login", json={"username": user, "password": "123456"})
    assert resp.status_code == 200, resp.text


@pytest.mark.asyncio
async def test_import_folder_creates_version_and_serves_files(source_folder: Path) -> None:
    await init_db()
    client = await _client()
    try:
        await _login(client)
        pid = (await client.post("/api/projects", json={"name": "HTML 版本测试"})).json()["id"]

        resp = await client.post(
            f"/api/projects/{pid}/html-versions",
            json={"source_dir": str(source_folder), "entry": "index.html", "label": "v6 样本"},
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["version_num"] >= 1
        assert body["manifest"]["repro"]["level"] == "self-contained"

        served = await client.get(f"/api/projects/{pid}/html-versions/{body['version_num']}/files/css/a.css")
        assert served.status_code == 200
        assert "body{color:#123}" in served.text
        assert served.headers["content-type"].startswith("text/css")
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_import_does_not_modify_source(source_folder: Path) -> None:
    await init_db()
    before = _sha(source_folder / "index.html")
    client = await _client()
    try:
        await _login(client)
        pid = (await client.post("/api/projects", json={"name": "只读源目录"})).json()["id"]
        resp = await client.post(
            f"/api/projects/{pid}/html-versions",
            json={"source_dir": str(source_folder), "entry": "index.html"},
        )
        assert resp.status_code == 201, resp.text
    finally:
        await client.aclose()
    assert _sha(source_folder / "index.html") == before


@pytest.mark.asyncio
async def test_traversal_in_served_path_is_refused(source_folder: Path) -> None:
    await init_db()
    client = await _client()
    try:
        await _login(client)
        pid = (await client.post("/api/projects", json={"name": "越界测试"})).json()["id"]
        resp = await client.post(
            f"/api/projects/{pid}/html-versions",
            json={"source_dir": str(source_folder), "entry": "index.html"},
        )
        version = resp.json()["version_num"]
        bad = await client.get(f"/api/projects/{pid}/html-versions/{version}/files/..%2F..%2Fsecret")
        assert bad.status_code in {403, 404}
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_other_user_cannot_read_project_versions(source_folder: Path) -> None:
    await init_db()
    owner = await _client()
    try:
        await _login(owner, "zhangsan")
        pid = (await owner.post("/api/projects", json={"name": "私有项目"})).json()["id"]
        resp = await owner.post(
            f"/api/projects/{pid}/html-versions",
            json={"source_dir": str(source_folder), "entry": "index.html"},
        )
        version = resp.json()["version_num"]
    finally:
        await owner.aclose()

    other = await _client()
    try:
        await _login(other, "lisi")
        denied = await other.get(f"/api/projects/{pid}/html-versions/{version}/files/index.html")
        assert denied.status_code == 404
    finally:
        await other.aclose()


@pytest.mark.asyncio
async def test_invalid_entry_is_rejected(source_folder: Path) -> None:
    await init_db()
    client = await _client()
    try:
        await _login(client)
        pid = (await client.post("/api/projects", json={"name": "入口错误"})).json()["id"]
        resp = await client.post(
            f"/api/projects/{pid}/html-versions",
            json={"source_dir": str(source_folder), "entry": "missing.html"},
        )
        assert resp.status_code == 400
    finally:
        await client.aclose()


async def _import_version(client: httpx.AsyncClient, pid: str, src: Path) -> int:
    resp = await client.post(
        f"/api/projects/{pid}/html-versions",
        json={"source_dir": str(src), "entry": "index.html"},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["version_num"]


@pytest.mark.asyncio
async def test_states_elements_and_relations_persist_across_requests(source_folder: Path) -> None:
    await init_db()
    client = await _client()
    try:
        await _login(client)
        pid = (await client.post("/api/projects", json={"name": "状态持久化"})).json()["id"]
        v = await _import_version(client, pid, source_folder)
        base = f"/api/projects/{pid}/html-versions/{v}"

        assert (await client.post(f"{base}/states", json={"state_id": "s0", "name": "初始"})).status_code == 201
        assert (await client.post(f"{base}/states", json={"state_id": "s1", "name": "规则配置", "parent_state_id": "s0", "steps": [{"action": "click", "target_key": "btn#save"}]})).status_code == 201

        same = {"state_element_key": "button#save", "label": "保存", "semantic": {"class": "btn"}}
        a = await client.post(f"{base}/elements", json={"object_id": "obj-a", "state_id": "s0", **same})
        b = await client.post(f"{base}/elements", json={"object_id": "obj-b", "state_id": "s1", **same})
        assert a.status_code == 201 and b.status_code == 201

        rel = await client.post(f"{base}/relations", json={"from_object_id": "obj-a", "to_object_id": "obj-b", "kind": "navigates_to", "note": "保存后进入规则配置"})
        assert rel.status_code == 201

        states = (await client.get(f"{base}/states")).json()
        assert {s["state_id"] for s in states["states"]} == {"s0", "s1"}
        assert len(states["objects"]) == 2
        assert states["relations"][0]["kind"] == "navigates_to"
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_same_state_element_cannot_be_locked_twice(source_folder: Path) -> None:
    await init_db()
    client = await _client()
    try:
        await _login(client)
        pid = (await client.post("/api/projects", json={"name": "重复锁定"})).json()["id"]
        v = await _import_version(client, pid, source_folder)
        base = f"/api/projects/{pid}/html-versions/{v}"
        await client.post(f"{base}/states", json={"state_id": "s0", "name": "初始"})
        first = await client.post(f"{base}/elements", json={"object_id": "obj-a", "state_id": "s0", "state_element_key": "k", "label": "A"})
        assert first.status_code == 201
        dup = await client.post(f"{base}/elements", json={"object_id": "obj-b", "state_id": "s0", "state_element_key": "k", "label": "A"})
        assert dup.status_code == 201
        assert dup.json()["object_id"] == "obj-a"
        states = (await client.get(f"{base}/states")).json()
        assert [o["object_id"] for o in states["objects"]] == ["obj-a"]
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_sfs_draft_snapshot_and_restore(source_folder: Path) -> None:
    await init_db()
    client = await _client()
    try:
        await _login(client)
        pid = (await client.post("/api/projects", json={"name": "SFS 快照"})).json()["id"]
        v = await _import_version(client, pid, source_folder)
        base = f"/api/projects/{pid}/html-versions/{v}/sfs"

        draft = {"doc_id": "doc1", "title": "规则配置界面", "body_md": "## 规则配置界面\n- 保存规则", "scope_object_ids": ["obj-a"]}
        assert (await client.put(f"{base}/draft", json=draft)).status_code == 200
        snap = await client.post(f"{base}/doc1/snapshots")
        assert snap.status_code == 201
        number = snap.json()["number"]

        draft["body_md"] = "已修改"
        await client.put(f"{base}/draft", json=draft)

        frozen = (await client.get(f"{base}/doc1/snapshots/{number}")).json()
        assert frozen["draft"]["body_md"] == "## 规则配置界面\n- 保存规则"
        assert (await client.get(f"{base}/doc1/draft")).json()["body_md"] == "已修改"
        assert [s["number"] for s in (await client.get(f"{base}/doc1/snapshots")).json()] == [number]
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_snapshot_without_draft_is_not_found(source_folder: Path) -> None:
    await init_db()
    client = await _client()
    try:
        await _login(client)
        pid = (await client.post("/api/projects", json={"name": "无草稿快照"})).json()["id"]
        v = await _import_version(client, pid, source_folder)
        resp = await client.post(f"/api/projects/{pid}/html-versions/{v}/sfs/ghost/snapshots")
        assert resp.status_code == 404
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_other_user_cannot_touch_states_or_drafts(source_folder: Path) -> None:
    await init_db()
    owner = await _client()
    try:
        await _login(owner, "zhangsan")
        pid = (await owner.post("/api/projects", json={"name": "他人不可写"})).json()["id"]
        v = await _import_version(owner, pid, source_folder)
    finally:
        await owner.aclose()

    other = await _client()
    try:
        await _login(other, "lisi")
        base = f"/api/projects/{pid}/html-versions/{v}"
        assert (await other.get(f"{base}/states")).status_code == 404
        assert (await other.post(f"{base}/states", json={"state_id": "x", "name": "x"})).status_code == 404
        assert (await other.put(f"{base}/sfs/draft", json={"doc_id": "d", "title": "t"})).status_code == 404
    finally:
        await other.aclose()


@pytest.mark.asyncio
async def test_same_name_state_registration_reuses_existing_state(source_folder: Path) -> None:
    await init_db()
    client = await _client()
    try:
        await _login(client)
        pid = (await client.post("/api/projects", json={"name": "同名状态复用"})).json()["id"]
        v = await _import_version(client, pid, source_folder)
        base = f"/api/projects/{pid}/html-versions/{v}"
        first = (await client.post(f"{base}/states", json={"state_id": "a1", "name": "规则配置"})).json()
        again = (await client.post(f"{base}/states", json={"state_id": "a2", "name": "规则配置"})).json()
        assert first["state_id"] == "a1"
        assert again["state_id"] == "a1"
        assert [s["name"] for s in again["graph"]["states"]].count("规则配置") == 1
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_analysis_reports_phases_and_blocks_until_decision_answered(tmp_path: Path) -> None:
    src = tmp_path / "dep"
    src.mkdir()
    (src / "index.html").write_text('<script>fetch("/api/rules")</script>', encoding="utf-8")
    await init_db()
    client = await _client()
    try:
        await _login(client)
        pid = (await client.post("/api/projects", json={"name": "分析决策"})).json()["id"]
        v = await _import_version(client, pid, src)
        base = f"/api/projects/{pid}/html-versions/{v}/analysis"
        started = await client.post(base)
        assert started.status_code == 202, started.text
        job = started.json()
        jid = job["job_id"]
        assert job["pending_decision_ids"] == ["scope:index.html"]
        phases = {p["name"]: p["status"] for p in job["phases"]}
        assert phases["准备输入"] == "done"
        assert phases["等待决策"] == "waiting_decision"

        polled = (await client.get(f"{base}/{jid}")).json()
        assert polled["events"], "events should be returned"
        last = polled["events"][-1]["seq"]
        again = (await client.get(f"{base}/{jid}?after_seq={last}")).json()
        assert again["events"] == []

        answer = await client.post(
            f"{base}/{jid}/decisions/scope:index.html",
            json={"answer": "排除出 SFS 范围", "note": "仅原型"},
        )
        assert answer.status_code == 200, answer.text
        assert answer.json()["pending_decision_ids"] == []
        second = await client.post(
            f"{base}/{jid}/decisions/scope:index.html",
            json={"answer": "纳入 SFS 范围"},
        )
        assert second.status_code == 400
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_analysis_is_isolated_to_owner(source_folder: Path) -> None:
    await init_db()
    owner = await _client()
    try:
        await _login(owner, "zhangsan")
        pid = (await owner.post("/api/projects", json={"name": "分析隔离"})).json()["id"]
        v = await _import_version(owner, pid, source_folder)
        jid = (await owner.post(f"/api/projects/{pid}/html-versions/{v}/analysis")).json()["job_id"]
    finally:
        await owner.aclose()

    other = await _client()
    try:
        await _login(other, "lisi")
        resp = await other.get(f"/api/projects/{pid}/html-versions/{v}/analysis/{jid}")
        assert resp.status_code == 404
    finally:
        await other.aclose()


@pytest.mark.asyncio
async def test_corrupt_persisted_state_graph_returns_409_not_500(source_folder: Path) -> None:
    await init_db()
    client = await _client()
    try:
        await _login(client)
        project = (await client.post("/api/projects", json={"name": "损坏状态"})).json()
        pid = project["id"]
        page_id = next(page["id"] for page in project["pages"] if page["page_type"] == "screen")
        v = await _import_version(client, pid, source_folder)
        base = f"/api/projects/{pid}/html-versions/{v}"
        await client.post(f"{base}/states", json={"state_id": "s0", "name": "初始"})
        async with async_session_factory() as db:
            entry = await db.scalar(select(ProjectVersion.nas_path).where(
                ProjectVersion.page_id == page_id, ProjectVersion.version_num == v
            ))
        path = get_nas_version_root("zhangsan", pid, v, page_id, nas_path=entry) / "html_states.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["states"].append({**data["states"][0], "state_id": "dup"})
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        resp = await client.get(f"{base}/states")
        assert resp.status_code == 409
        assert "已损坏" in resp.json()["detail"]
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_skeleton_endpoint_groups_scoped_elements_by_screen(source_folder: Path) -> None:
    await init_db()
    client = await _client()
    try:
        await _login(client)
        pid = (await client.post("/api/projects", json={"name": "骨架"})).json()["id"]
        v = await _import_version(client, pid, source_folder)
        base = f"/api/projects/{pid}/html-versions/{v}"
        await client.post(f"{base}/states", json={"state_id": "s0", "name": "正常扫描界面"})
        await client.post(f"{base}/states", json={"state_id": "s1", "name": "规则配置界面"})
        await client.post(f"{base}/elements", json={"object_id": "obj-a", "state_id": "s0", "state_element_key": "k", "label": "保存"})
        await client.post(f"{base}/elements", json={"object_id": "obj-b", "state_id": "s1", "state_element_key": "k", "label": "保存"})
        resp = await client.post(f"{base}/sfs/skeleton", json={"scope_object_ids": ["obj-a", "obj-b"]})
        assert resp.status_code == 200, resp.text
        md = resp.json()["markdown"]
        assert "## 正常扫描界面" in md and "## 规则配置界面" in md
        assert md.count("| 保存 |") == 2
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_skeleton_is_refused_to_other_user(source_folder: Path) -> None:
    await init_db()
    owner = await _client()
    try:
        await _login(owner, "zhangsan")
        pid = (await owner.post("/api/projects", json={"name": "骨架隔离"})).json()["id"]
        v = await _import_version(owner, pid, source_folder)
    finally:
        await owner.aclose()
    other = await _client()
    try:
        await _login(other, "lisi")
        resp = await other.post(f"/api/projects/{pid}/html-versions/{v}/sfs/skeleton", json={"scope_object_ids": []})
        assert resp.status_code == 404
    finally:
        await other.aclose()


@pytest.mark.asyncio
async def test_candidates_are_saved_on_the_owners_job(source_folder: Path) -> None:
    await init_db()
    client = await _client()
    try:
        await _login(client)
        pid = (await client.post("/api/projects", json={"name": "候选上报"})).json()["id"]
        v = await _import_version(client, pid, source_folder)
        base = f"/api/projects/{pid}/html-versions/{v}/analysis"
        jid = (await client.post(base)).json()["job_id"]
        resp = await client.put(
            f"{base}/{jid}/candidates",
            json={"candidates": [{"key": "body > button:nth-of-type(1)", "label": "下一位", "action": "next"}]},
        )
        assert resp.status_code == 200, resp.text
        assert [c["label"] for c in resp.json()["candidates"]] == ["下一位"]
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_other_user_cannot_report_candidates(source_folder: Path) -> None:
    await init_db()
    owner = await _client()
    try:
        await _login(owner, "zhangsan")
        pid = (await owner.post("/api/projects", json={"name": "候选隔离"})).json()["id"]
        v = await _import_version(owner, pid, source_folder)
        jid = (await owner.post(f"/api/projects/{pid}/html-versions/{v}/analysis")).json()["job_id"]
    finally:
        await owner.aclose()
    other = await _client()
    try:
        await _login(other, "lisi")
        resp = await other.put(
            f"/api/projects/{pid}/html-versions/{v}/analysis/{jid}/candidates",
            json={"candidates": [{"key": "k", "label": "x"}]},
        )
        assert resp.status_code == 404
    finally:
        await other.aclose()


@pytest.mark.asyncio
async def test_upload_folder_creates_version_and_serves_files() -> None:
    await init_db()
    client = await _client()
    try:
        await _login(client)
        pid = (await client.post("/api/projects", json={"name": "上传导入"})).json()["id"]
        resp = await client.post(
            f"/api/projects/{pid}/html-versions/upload",
            data={"entry": "index.html", "label": "上传样本"},
            files=[
                ("files", ("index.html", b'<link href="css/a.css"><p>upload</p>', "text/html")),
                ("files", ("css/a.css", b"body{color:#345}", "text/css")),
            ],
        )
        assert resp.status_code == 201, resp.text
        v = resp.json()["version_num"]
        assert resp.json()["manifest"]["repro"]["level"] == "self-contained"
        served = await client.get(f"/api/projects/{pid}/html-versions/{v}/files/css/a.css")
        assert served.status_code == 200 and "body{color:#345}" in served.text
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_workbench_separates_equal_version_numbers_by_page():
    await init_db()
    client = await _client()
    try:
        await _login(client)
        project = (await client.post("/api/projects", json={"name": "页面级工作台"})).json()
        first = next(page for page in project["pages"] if page["page_type"] == "screen")
        second = (await client.post(f"/api/projects/{project['id']}/pages", json={"name": "第二页"})).json()
        first_url, second_url = [f"/api/pages/{page['id']}/html-versions" for page in (first, second)]
        for url, marker in [(first_url, b"first"), (second_url, b"second")]:
            result = await client.post(f"{url}/upload", files={"files": ("index.html", b"<p>" + marker + b"</p>")})
            assert result.status_code == 201, result.text
            assert result.json()["version_num"] == 1
            assert marker in (await client.get(f"{url}/1/files/index.html")).content
        legacy = f"/api/projects/{project['id']}/html-versions/1"
        assert b"first" in (await client.get(f"{legacy}/files/index.html")).content
        draft = {"doc_id": "doc", "title": "页面一"}
        assert (await client.put(f"{first_url}/1/sfs/draft", json=draft)).status_code == 200
        assert (await client.get(f"{second_url}/1/sfs/doc/draft")).status_code == 404
        job = (await client.post(f"{first_url}/1/analysis")).json()["job_id"]
        assert (await client.get(f"{second_url}/1/analysis/{job}")).status_code == 404
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_upload_refuses_traversal_names() -> None:
    await init_db()
    client = await _client()
    try:
        await _login(client)
        pid = (await client.post("/api/projects", json={"name": "上传越界"})).json()["id"]
        resp = await client.post(
            f"/api/projects/{pid}/html-versions/upload",
            data={"entry": "index.html"},
            files=[
                ("files", ("../evil.html", b"x", "text/html")),
                ("files", ("index.html", b"<p>x</p>", "text/html")),
            ],
        )
        assert resp.status_code == 400
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_other_user_cannot_upload_into_project() -> None:
    await init_db()
    owner = await _client()
    try:
        await _login(owner, "zhangsan")
        pid = (await owner.post("/api/projects", json={"name": "上传隔离"})).json()["id"]
    finally:
        await owner.aclose()
    other = await _client()
    try:
        await _login(other, "lisi")
        resp = await other.post(
            f"/api/projects/{pid}/html-versions/upload",
            data={"entry": "index.html"},
            files=[("files", ("index.html", b"<p>x</p>", "text/html"))],
        )
        assert resp.status_code == 404
    finally:
        await other.aclose()


@pytest.mark.asyncio
async def test_deleted_workbench_version_is_hidden():
    await init_db()
    client = await _client()
    try:
        await _login(client)
        project = (await client.post("/api/projects", json={"name": "Deleted HTML"})).json()
        screen = next(pg for pg in project["pages"] if pg["page_type"] == "screen")
        page = f"/api/pages/{screen['id']}"
        result = await client.post(
            f"{page}/html-versions/upload", files={"files": ("index.html", b"<p>demo</p>")}
        )
        assert result.status_code == 201, result.text
        urls = [
            f"{scope}/html-versions/1/{path}"
            for scope in (page, f"/api/projects/{project['id']}")
            for path in ("manifest", "files/index.html")
        ]
        assert [(await client.get(url)).status_code for url in urls] == [200] * len(urls)
        assert (await client.delete(f"{page}/versions/1")).status_code == 200
        assert [(await client.get(url)).status_code for url in urls] == [404] * len(urls)
    finally:
        await client.aclose()
