from __future__ import annotations

import asyncio
import json
import re
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import AsyncIterator, Optional

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.crypto import decrypt_api_key
from app.database import async_session_factory
from app.models import Project, ProjectVersion, Run, SfsRun, SfsRunEvent, UserSetting, utcnow
from app.profiles import get_experiment_profile
from app.runners import AgentRunContext, get_agent_runner
from app.runners.base import CardStatus, CardType
from app.sanitizer import humanize_error, sanitize_text
from app.schemas import SfsRunOut, StandardTraceEvent
from app.storage import get_project_sfs_dir, read_nas_version_html


_TEMPLATE_PATH = Path(__file__).resolve().parents[2] / ".claude" / "skills" / "reverse-sfs-zh" / "sfs_template.md"
_REQUIRED_SECTIONS = ("需求目标", "功能描述", "字段资源", "界面设计")
_TOP_LEVEL_ORDER = ("需求目标", "功能描述", "字段资源", "界面设计")
_SAFE_EXTENSIONS = {".html", ".htm", ".css", ".js", ".mjs", ".json", ".svg", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".woff", ".woff2", ".ttf"}
_MAX_FILE_SIZE = 4 * 1024 * 1024
_MAX_TOTAL_SIZE = 20 * 1024 * 1024
_MAX_FILES = 200


class SfsEventBus:
    def __init__(self) -> None:
        self._subscribers: dict[str, set[asyncio.Queue[Optional[dict]]]] = {}

    def subscribe(self, run_id: str) -> asyncio.Queue[Optional[dict]]:
        queue: asyncio.Queue[Optional[dict]] = asyncio.Queue(maxsize=256)
        self._subscribers.setdefault(run_id, set()).add(queue)
        return queue

    def unsubscribe(self, run_id: str, queue: asyncio.Queue[Optional[dict]]) -> None:
        subscribers = self._subscribers.get(run_id)
        if subscribers:
            subscribers.discard(queue)
            if not subscribers:
                self._subscribers.pop(run_id, None)

    def publish(self, run_id: str, message: Optional[dict]) -> None:
        for queue in list(self._subscribers.get(run_id, ())):
            try:
                queue.put_nowait(message)
            except asyncio.QueueFull:
                try:
                    queue.get_nowait()
                    queue.put_nowait(message)
                except Exception:
                    pass


class SfsManager:
    def __init__(self) -> None:
        self.bus = SfsEventBus()
        self.tasks: dict[str, asyncio.Task] = {}
        self._seq: dict[str, int] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def _emit(self, run_id: str, card_type: CardType, card_status: CardStatus, title: str, detail: str = "") -> None:
        lock = self._locks.setdefault(run_id, asyncio.Lock())
        async with lock:
            seq = self._seq.get(run_id, 0) + 1
            self._seq[run_id] = seq
            event = StandardTraceEvent(
                run_id=run_id,
                seq=seq,
                card_type=card_type,
                status=card_status,
                title=sanitize_text(title, 240),
                detail=sanitize_text(detail, 3000),
                duration_ms=0,
                timestamp=datetime.now(timezone.utc).isoformat(),
            )
            async with async_session_factory() as db:
                db.add(SfsRunEvent(run_id=run_id, seq=seq, card_type=card_type, payload_json=event.model_dump_json()))
                await db.commit()
            self.bus.publish(run_id, {"event": "trace", "data": event.model_dump()})

    @staticmethod
    def _validate_relative_path(value: str) -> Path:
        path = Path(value.replace("\\", "/"))
        if path.is_absolute() or not path.parts or ".." in path.parts or any(part in {"", "."} for part in path.parts):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="导入文件路径非法")
        if path.suffix.lower() not in _SAFE_EXTENSIONS:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"不支持导入文件类型：{path.suffix}")
        return path

    def _write_files(self, root: Path, files: list[tuple[str, bytes]]) -> dict:
        if not files or len(files) > _MAX_FILES:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"导入文件数量必须为 1-{_MAX_FILES}")
        total = 0
        entries = []
        for name, data in files:
            rel = self._validate_relative_path(name)
            if len(data) > _MAX_FILE_SIZE:
                raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail=f"单个导入文件不能超过 {_MAX_FILE_SIZE // 1024 // 1024}MB")
            total += len(data)
            if total > _MAX_TOTAL_SIZE:
                raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="导入文件总大小不能超过 20MB")
            target = (root / rel).resolve()
            if root.resolve() not in target.parents:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="检测到目录穿越路径")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            entries.append({"path": rel.as_posix(), "bytes": len(data)})
        html_files = sorted(item["path"] for item in entries if Path(item["path"]).suffix.lower() in {".html", ".htm"})
        if not html_files:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="输入中至少需要一个 HTML 文件")
        return {"files": entries, "html_files": html_files, "file_count": len(entries), "total_bytes": total}

    async def start_run(self, db: AsyncSession, user_ldap: str, project_id: str, source: str, version_num: Optional[int], include_session: bool, instruction: str, files: Optional[list[tuple[str, bytes]]] = None, page_id: Optional[str] = None) -> SfsRun:
        project = await db.get(Project, project_id)
        if not project or project.owner_ldap != user_ldap:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="项目不存在或无访问权限")
        if source == "version":
            if not version_num:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="请选择历史版本")
            selected_version = version_num
        elif source == "latest":
            selected_version = project.current_version
        else:
            selected_version = None
        if source in {"latest", "version"} and not selected_version:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="项目暂无可分析的 HTML 版本")
        setting = await db.get(UserSetting, user_ldap)
        if setting:
            try:
                api_key = decrypt_api_key(setting.api_key_encrypted)
            except ValueError as exc:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"API_KEY_REQUIRED: {exc}")
        elif settings.require_byok:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="API_KEY_REQUIRED: 请先配置个人 API Key")
        else:
            api_key = settings.llm_api_key
        run = SfsRun(project_id=project_id, user_ldap=user_ldap, source=source, version_num=selected_version, include_session=include_session, instruction=instruction.strip())
        db.add(run)
        await db.commit()
        run = await self.get_run(db, user_ldap, run.id)
        task = asyncio.create_task(self._execute(run.id, user_ldap, project_id, source, selected_version, include_session, instruction.strip(), files or [], project.session_id, api_key, setting), name=f"sfs-run-{run.id}")
        self.tasks[run.id] = task
        return run

    async def _execute(self, run_id: str, user_ldap: str, project_id: str, source: str, version_num: Optional[int], include_session: bool, instruction: str, files: list[tuple[str, bytes]], session_id: Optional[str], api_key: str, setting: Optional[UserSetting]) -> None:
        self._seq[run_id] = 0
        self._locks[run_id] = asyncio.Lock()
        final_status = "failed"
        error = None
        markdown = None
        warnings: list[str] = []
        try:
            root = get_project_sfs_dir(user_ldap, project_id, run_id)
            input_root = root / "input"
            if source in {"latest", "version"}:
                html = read_nas_version_html(user_ldap, project_id, int(version_num or 0), page_id=page_id)
                input_manifest = self._write_files(input_root, [("index.html", html.encode("utf-8"))])
            else:
                input_manifest = self._write_files(input_root, files)
            (root / "input-manifest.json").write_text(json.dumps(input_manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            await self._emit(run_id, "read", "success", "已建立隔离输入快照", f"{input_manifest['file_count']} 个文件，{input_manifest['total_bytes']} bytes")
            facts_path = root / "static-facts.json"
            script = Path(__file__).resolve().parents[2] / ".claude" / "skills" / "reverse-sfs-zh" / "scripts" / "extract_html_facts.py"
            proc = await asyncio.create_subprocess_exec("python3", "-I", str(script), str(input_root), "--output", str(facts_path), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            _, stderr = await proc.communicate()
            if proc.returncode != 0:
                raise RuntimeError(f"事实提取失败：{stderr.decode('utf-8', errors='replace')[:500]}")
            facts = json.loads(facts_path.read_text(encoding="utf-8"))
            session_summary = await self._session_summary(project_id, user_ldap) if include_session else "本次未纳入聊天 session。"
            manifest = {"source": source, "version_num": version_num, **input_manifest, "session_summary": session_summary}
            (root / "session-summary.json").write_text(json.dumps({"included": include_session, "summary": session_summary}, ensure_ascii=False, indent=2), encoding="utf-8")
            skill_path = Path(__file__).resolve().parents[2] / ".claude" / "skills" / "reverse-sfs-zh" / "SKILL.md"
            skill = skill_path.read_text(encoding="utf-8")
            prompt = self._prompt(root, skill, facts, manifest, include_session, instruction)
            user_home = Path(settings.cc_home_root) / user_ldap
            user_home.mkdir(parents=True, exist_ok=True)
            harness = json.loads(setting.harness_json) if setting and setting.harness_json else {}
            model = (setting.preferred_model if setting and setting.preferred_model else settings.locked_model_id).strip()
            gateway = (setting.gateway_base_url if setting and setting.gateway_base_url else settings.llm_gateway_base_url).strip()
            ctx = AgentRunContext(run_id=run_id, project_id=project_id, user_ldap=user_ldap, project_dir=root, prompt=prompt, session_id=None, baseline_version=0, pending_revert_note=None, model_name=model, gateway_base_url=gateway, api_key=api_key, allowed_tools="Read,Write,Edit,Glob,Grep", max_tokens=int(harness.get("gen_max_output_tokens", 64000)), timeout_seconds=min(int(harness.get("gen_timeout_seconds", settings.run_timeout_seconds)), settings.run_timeout_seconds), user_home_dir=user_home, task_kind="sfs")
            await self._emit(run_id, "thinking", "running", "正在使用中文 SFS Skill 分析输入事实", "仅允许读取隔离输入和写入 SFS 草稿")
            runner = get_agent_runner("cc_cli")
            await asyncio.wait_for(runner.run(ctx, lambda card, state, title, detail, duration: self._emit(run_id, card, state, title, detail)), timeout=ctx.timeout_seconds)
            output = root / "SFS-draft.md"
            if not output.exists():
                raise ValueError("模型未生成 SFS-draft.md")
            markdown = output.read_text(encoding="utf-8", errors="replace")
            warnings.append(f"草稿已生成，共 {len(markdown)} 字符")
            top = [line[2:].strip() for line in markdown.splitlines() if line.startswith("# ")]
            top = [re.sub(r"^\d+[.\s]*", "", h) for h in top]
            missing = [name for name in _TOP_LEVEL_ORDER if not any(name in h for h in top)]
            positions = [next((i for i, h in enumerate(top) if name in h), None) for name in _TOP_LEVEL_ORDER]
            present = [pos for pos in positions if pos is not None]
            if present != sorted(present):
                missing.append("章节顺序错误")
            if missing:
                warnings.append("缺少必要章节：" + "、".join(missing))
                raise ValueError("SFS 草稿缺少必要章节：" + "、".join(missing))
            actions = facts.get("action_names") or []
            uncovered = [name for name in actions if name not in markdown]
            if actions:
                warnings.append(f"动作覆盖 {len(actions) - len(uncovered)}/{len(actions)}")
            if uncovered:
                warnings.append("未覆盖动作：" + "、".join(uncovered))
                markdown += "\n\n## 待确认：未覆盖的交互动作\n\n" + "\n".join(f"- `{name}`：源码中存在该动作，草稿未描述，需人工补充或确认。" for name in uncovered) + "\n"
            final_status = "success"
            await self._emit(run_id, "validate", "success", "SFS 草稿校验通过", f"已生成 {len(markdown)} 字符 Markdown，{'存在未覆盖动作' if uncovered else '动作全部覆盖'}")
            async with async_session_factory() as db:
                await db.execute(update(SfsRun).where(SfsRun.id == run_id).values(markdown=markdown, facts_json=json.dumps(facts, ensure_ascii=False), manifest_json=json.dumps(manifest, ensure_ascii=False), warnings_json=json.dumps(warnings, ensure_ascii=False), status=final_status, finished_at=utcnow()))
                await db.commit()
        except asyncio.CancelledError:
            final_status = "cancelled"
            error = "SFS 任务已被中止"
        except Exception as exc:
            error = humanize_error(exc)
            await self._emit(run_id, "validate", "error", "SFS 生成失败", error)
        finally:
            async with async_session_factory() as db:
                await db.execute(update(SfsRun).where(SfsRun.id == run_id).values(status=final_status, error_message_safe=error, finished_at=utcnow(), markdown=markdown, warnings_json=json.dumps(warnings, ensure_ascii=False)))
                await db.commit()
            self.bus.publish(run_id, {"event": "done", "data": {"run_id": run_id, "status": final_status, "markdown": markdown, "warnings": warnings, "error_message_safe": error}})
            self.bus.publish(run_id, None)
            self.tasks.pop(run_id, None)
            self._seq.pop(run_id, None)
            self._locks.pop(run_id, None)

    @staticmethod
    async def _session_summary(project_id: str, user_ldap: str) -> str:
        async with async_session_factory() as db:
            result = await db.execute(
                select(Run)
                .where(Run.project_id == project_id, Run.user_ldap == user_ldap, Run.status != "running")
                .order_by(Run.created_at.desc())
                .limit(6)
            )
            runs = list(reversed(result.scalars().all()))
        if not runs:
            return "当前项目暂无已完成的聊天任务。"
        lines = [f"{i}. [{r.status}] " + " ".join(r.prompt.split())[:120] for i, r in enumerate(runs, 1)]
        return "以下为项目最近已完成的聊天任务（仅提示词摘要，未包含模型原始输出或内部会话文件）：\n" + "\n".join(lines)

    @staticmethod
    def _prompt(root: Path, skill: str, facts: dict, manifest: dict, include_session: bool, instruction: str) -> str:
        return f"""你负责生成一份真实可审查的中文案例格式 SFS 文档，不是固定模板演示。\n\n必须先读取：\n- {root / 'input-manifest.json'}\n- {root / 'static-facts.json'}\n- {root / 'input'} 下完整 HTML/资源\n- {root / 'session-summary.json'}\n\n必须把最终文档写入：{root / 'SFS-draft.md'}。不得修改 input 目录，不得读取 .context/sessions，不得虚构源码没有证据的业务规则、接口、权限或临床结论。\n\n文档结构必须严格遵循以下模板（章节顺序、表头、列数不得改变；无内容的章节写“待确认”，不得删除）：\n{_TEMPLATE_PATH.read_text(encoding='utf-8')}\n\n中文 Skill 规范：\n{skill}\n\n静态事实摘要（不含源码）：\n{json.dumps({k: v for k, v in facts.items() if k != 'actions_source'}, ensure_ascii=False, indent=2)}\n\n动作处理源码（actions 对象，每个动作都必须在草稿中有对应描述或列入待确认）：\n{facts.get('actions_source', '')}\n\n输入清单：\n{json.dumps(manifest, ensure_ascii=False, indent=2)}\n\n会话是否纳入：{include_session}\n会话摘要（来自 session-summary.json，仅作上下文线索，需标注为上下文而非已实现事实）：\n{manifest.get('session_summary', '本次未纳入')}\n补充说明：{instruction or '无'}\n\n输出必须使用简体中文并接近案例 SFS 章节/表格格式，区分 Demo 已实现、Demo 模拟、上下文线索、推断和待确认；完成写入后停止。"""

    async def get_run(self, db: AsyncSession, user_ldap: str, run_id: str) -> SfsRun:
        result = await db.execute(select(SfsRun).options(selectinload(SfsRun.events)).where(SfsRun.id == run_id))
        run = result.scalar_one_or_none()
        if not run or run.user_ldap != user_ldap:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="SFS 任务不存在或无权限")
        return run

    async def stream(self, run_id: str, after_seq: int = 0) -> AsyncIterator[dict]:
        queue = self.bus.subscribe(run_id)
        last = after_seq
        try:
            async with async_session_factory() as db:
                run = await db.get(SfsRun, run_id)
                if not run:
                    yield {"event": "error", "data": json.dumps({"detail": "任务不存在"}, ensure_ascii=False)}
                    return
                rows = await db.execute(select(SfsRunEvent).where(SfsRunEvent.run_id == run_id, SfsRunEvent.seq > after_seq).order_by(SfsRunEvent.seq.asc()))
                for row in rows.scalars().all():
                    last = max(last, row.seq)
                    yield {"event": "trace", "data": row.payload_json}
                if run.status != "running":
                    yield {"event": "done", "data": json.dumps({"run_id": run.id, "status": run.status, "markdown": run.markdown, "warnings": json.loads(run.warnings_json or "[]"), "error_message_safe": run.error_message_safe}, ensure_ascii=False)}
                    return
            while True:
                try:
                    message = await asyncio.wait_for(queue.get(), timeout=15)
                except asyncio.TimeoutError:
                    yield {"event": "ping", "data": json.dumps({"ts": datetime.now(timezone.utc).isoformat()})}
                    continue
                if message is None:
                    break
                if message["event"] == "trace":
                    seq = int(message["data"].get("seq", 0))
                    if seq <= last:
                        continue
                    last = seq
                yield {"event": message["event"], "data": json.dumps(message["data"], ensure_ascii=False)}
        finally:
            self.bus.unsubscribe(run_id, queue)


sfs_manager = SfsManager()
