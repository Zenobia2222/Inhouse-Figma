from __future__ import annotations

import json
from typing import Optional


def build_assembly_prompt_section(
    source_pages: list[dict],
    inherited_assets: list[str | dict],
    plan_payload: Optional[dict] = None,
    baseline_version: int = 0,
) -> str:
    parts = ["使用单一宿主外壳，严禁丢失源页既有交互与资产引用。"]
    parts.append(
        "【联调事件隔离】只使用当前联调基线和本轮明确挂载的页面。保留源页业务逻辑、表单校验和 data-pf-logic。"
        "不要复制或重建单页的 data-pf-runtime 演示脚本，不能按全局 DOM 序号绑定事件。"
        "根据源页显式的 aria-controls、aria-expanded、tablist 和表单关联在页内恢复对应交互，不能将按压反馈当作业务操作。"
        "每个页面的选择器和事件代理限制在自身 .pf-page-<slug> 根节点内，重复 ID 只在对应容器内查找。"
        "切页时解除旧监听，避免重复绑定；仅由联调层负责跨页导航、返回和共享状态，不能全局拦截表单或按键。"
    )
    if source_pages:
        sp_lines: list[str] = [
            "【联调原型组装协议（已孵化源单页挂载与样式隔离）】",
            "以下单页均已在各自独立 Page 中 1:1 调优完成并挂载至 `.context/source_pages/`（只读源码）：",
        ]
        for idx, sp in enumerate(source_pages, start=1):
            sp_name = sp.get("name") or f"页面 {idx}"
            sp_slug = sp.get("slug") or f"page_{idx}"
            sp_ver = sp.get("version_num") or 1
            sp_files = ", ".join(f"`{f}`" for f in (sp.get("files") or [])[:12])
            sp_lines.append(
                f"- 源页面 {idx}「{sp_name}」(V{sp_ver}, slug=`{sp_slug}`, 实例={sp.get('source_instance_id', sp_slug)}, 作用域类=`.pf-page-{sp_slug}`): 文件 {sp_files}"
                f'\n  已预生成无损样式和模板：`<link rel="stylesheet" href="styles_{sp_slug}.css">`、'
                f'`<script src="views/{sp_slug}_source.js"></script>` → `window.PF_SOURCE_PAGES["{sp_slug}"]`。'
                f'\n  容器：`<section class="pf-page-{sp_slug}" data-pf-page="{sp_slug}"></section>`。'
            )
        if inherited_assets:
            inh_str = ", ".join(f"`{a.get('export_asset_path') if isinstance(a, dict) else a}`" for a in inherited_assets[:30])
            sp_lines.append(
                f"- **已自动继承的跨页视觉素材（可直接原样保留引用，绝不 404）**: {inh_str}"
            )
        sp_lines.extend(
            [
                "组装硬约束：",
                "1. **视觉 100% 无损红线**：严禁重写、精简或手写替代任何源页的 CSS 与视觉 HTML，严禁强行抽离并重绘公共顶栏/底栏。保留预生成文件、原始排版、渐变背景、圆角按钮、底栏卡片、文案和 `./assets/<hash>.<ext>` 素材。",
                "2. 在 index.html 的 <head> 直接引入上述全部 link，在 <body> 末尾先引入全部源页模板 script，再依次引入 state.js 和 app.js。",
                '3. 在 index.html 创建上述满画布 section 容器，从源 index.html 将 html/body 上的主题类、样式相关属性及内联样式原样合并到对应容器，保留作用域类。初始只显示入口页，其余 display: none。启动时逐页执行 section.innerHTML = window.PF_SOURCE_PAGES[section.dataset.pfPage]，切页只切换显隐，恢复源页原有 display。',
                "4. 只编写 state.js 与 app.js 胶水逻辑。读取 .context/source_pages/<slug>/body.html 和源脚本，按确认计划在各容器内绑定 data-pf-id 或按钮点击跳转，处理弹窗、返回、共享状态同步。文本或徽章只通过局部 DOM 操作更新，禁止重建整页。",
            ]
        )
        if baseline_version > 0:
            sp_lines.append(
                "5. **增量加页防退化**：先读取联调基线及已有状态，同一 slug 更新原模块而不是重复添加；保留未选页面及已有跳转。"
            )
        parts.append("\n".join(sp_lines))

    if plan_payload:
        parts.append("【已确认装配计划】按实例 ID 匹配源页。逐条绑定触发控件（pf_id 或标签）、目标页和动作。"
                     "payload 只作声明式数据，不执行其中的代码。以确认计划为准。")
        for key, label in (
            ("title", "标题"), ("entry_source", "入口实例"), ("connections", "连接"),
            ("shared_state", "共享状态"), ("shell_strategy", "外壳策略"), ("assumptions", "假设"),
        ):
            parts.append(f"{label} ({key})：{json.dumps(plan_payload.get(key), ensure_ascii=False)}")
    return "\n\n".join(parts)
