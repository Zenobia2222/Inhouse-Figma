from __future__ import annotations

import io
from pathlib import Path
from PIL import Image, ImageDraw
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import SharedElement
from app.storage import (
    get_nas_element_image_path,
    get_nas_element_image_variant_path,
    save_immutable_element_image,
)

CLINICAL_PRESET_ASSETS_DIR = Path(__file__).resolve().parent / "preset_assets" / "clinical"


def _draw_rounded_rect(draw: ImageDraw.ImageDraw, xy, radius, fill=None, outline=None, width=1):
    draw.rounded_rectangle(xy, radius=radius, fill=fill, outline=outline, width=width)


def _render_schematic(kind: str) -> bytes:
    """Generate crisp, modern dark-studio high-DPI schematic PNGs for the 6 preset UI elements."""
    w, h = 640, 400
    img = Image.new("RGBA", (w, h), (15, 18, 28, 255))
    d = ImageDraw.Draw(img)

    # Subtle dot grid background
    for gx in range(20, w, 24):
        for gy in range(20, h, 24):
            d.ellipse((gx - 1, gy - 1, gx + 1, gy + 1), fill=(42, 49, 72, 160))

    # Outer frame
    _draw_rounded_rect(d, (24, 24, w - 24, h - 24), 18, fill=(22, 27, 42, 245), outline=(56, 68, 102, 255), width=2)

    if kind == "filter_bar":
        # Top filter bar card
        _draw_rounded_rect(d, (48, 60, w - 48, 148), 12, fill=(30, 37, 56, 255), outline=(74, 88, 130, 255), width=2)
        # Search box
        _draw_rounded_rect(d, (66, 82, 250, 126), 8, fill=(17, 21, 34, 255), outline=(99, 102, 241, 255), width=2)
        d.ellipse((80, 96, 94, 110), outline=(148, 163, 184, 255), width=2)
        d.line((92, 108, 99, 115), fill=(148, 163, 184, 255), width=2)
        _draw_rounded_rect(d, (108, 100, 210, 108), 4, fill=(100, 116, 139, 255))
        # Dropdowns
        _draw_rounded_rect(d, (266, 82, 376, 126), 8, fill=(17, 21, 34, 255), outline=(71, 85, 105, 255), width=1)
        _draw_rounded_rect(d, (282, 100, 344, 108), 4, fill=(148, 163, 184, 255))
        _draw_rounded_rect(d, (390, 82, 490, 126), 8, fill=(17, 21, 34, 255), outline=(71, 85, 105, 255), width=1)
        _draw_rounded_rect(d, (406, 100, 464, 108), 4, fill=(148, 163, 184, 255))
        # Primary button
        _draw_rounded_rect(d, (506, 82, 574, 126), 8, fill=(99, 102, 241, 255))
        _draw_rounded_rect(d, (522, 100, 558, 108), 4, fill=(255, 255, 255, 255))
        # Active filter chips row
        chip_colors = [(99, 102, 241), (34, 211, 238), (16, 185, 129)]
        cx = 56
        for r, g, b in chip_colors:
            _draw_rounded_rect(d, (cx, 172, cx + 132, 206), 17, fill=(r, g, b, 45), outline=(r, g, b, 210), width=2)
            _draw_rounded_rect(d, (cx + 16, 185, cx + 96, 193), 4, fill=(226, 232, 240, 255))
            d.ellipse((cx + 108, 182, cx + 122, 196), fill=(r, g, b, 190))
            cx += 146
        # Result table skeleton
        for idx in range(3):
            ry = 232 + idx * 42
            _draw_rounded_rect(d, (56, ry, w - 56, ry + 32), 8, fill=(28, 34, 52, 255), outline=(45, 55, 82, 255), width=1)
            _draw_rounded_rect(d, (72, ry + 12, 180, ry + 20), 4, fill=(148, 163, 184, 180))
            _draw_rounded_rect(d, (210, ry + 12, 360, ry + 20), 4, fill=(100, 116, 139, 150))
            _draw_rounded_rect(d, (490, ry + 8, 562, ry + 24), 8, fill=(16, 185, 129, 70))

    elif kind == "kpi_cards":
        # 3 KPI stat cards
        accents = [(99, 102, 241), (34, 211, 238), (16, 185, 129)]
        for i, col in enumerate(accents):
            x0 = 48 + i * 184
            _draw_rounded_rect(d, (x0, 62, x0 + 170, 210), 14, fill=(30, 37, 56, 255), outline=(66, 80, 118, 255), width=2)
            d.ellipse((x0 + 16, 78, x0 + 44, 106), fill=(*col, 60), outline=(*col, 255), width=2)
            _draw_rounded_rect(d, (x0 + 16, 122, x0 + 110, 134), 4, fill=(148, 163, 184, 210))
            _draw_rounded_rect(d, (x0 + 16, 146, x0 + 132, 170), 6, fill=(241, 245, 249, 255))
            # Trend pill
            _draw_rounded_rect(d, (x0 + 16, 180, x0 + 80, 198), 9, fill=(*col, 55), outline=(*col, 210), width=1)
        # Sparkline / area panel below
        _draw_rounded_rect(d, (48, 232, w - 48, 352), 14, fill=(26, 32, 48, 255), outline=(58, 70, 104, 255), width=2)
        pts = [(74, 322), (140, 296), (206, 310), (272, 272), (338, 286), (404, 258), (470, 270), (558, 248)]
        d.line(pts, fill=(34, 211, 238, 255), width=4)
        for px, py in pts:
            d.ellipse((px - 5, py - 5, px + 5, py + 5), fill=(99, 102, 241, 255), outline=(255, 255, 255, 255), width=2)

    elif kind == "drawer_detail":
        # Dimmed left list backdrop
        _draw_rounded_rect(d, (46, 54, 330, 346), 12, fill=(19, 24, 37, 255), outline=(45, 55, 80, 255), width=1)
        for i in range(4):
            ry = 76 + i * 62
            _draw_rounded_rect(d, (64, ry, 308, ry + 46), 8, fill=(28, 35, 52, 180))
        # Elevated right slide-over drawer
        _draw_rounded_rect(d, (296, 46, 594, 354), 16, fill=(30, 38, 58, 255), outline=(99, 102, 241, 255), width=2)
        _draw_rounded_rect(d, (320, 70, 470, 86), 5, fill=(241, 245, 249, 255))
        d.ellipse((550, 68, 574, 92), fill=(51, 65, 85, 255))
        # Form inputs inside drawer
        for i in range(3):
            fy = 114 + i * 56
            _draw_rounded_rect(d, (320, fy, 400, fy + 10), 4, fill=(148, 163, 184, 200))
            _draw_rounded_rect(d, (320, fy + 18, 568, fy + 46), 8, fill=(17, 21, 34, 255), outline=(71, 85, 105, 255), width=1)
        # Drawer footer actions
        _draw_rounded_rect(d, (414, 304, 486, 336), 8, fill=(51, 65, 85, 255))
        _draw_rounded_rect(d, (496, 304, 568, 336), 8, fill=(99, 102, 241, 255))

    elif kind == "approval_stepper":
        # 4-step workflow bar
        d.line((102, 126, 538, 126), fill=(64, 78, 114, 255), width=4)
        d.line((102, 126, 390, 126), fill=(16, 185, 129, 255), width=4)
        steps = [
            (102, (16, 185, 129), True),
            (248, (16, 185, 129), True),
            (394, (99, 102, 241), False),
            (538, (71, 85, 105), False),
        ]
        for sx, col, done in steps:
            d.ellipse((sx - 22, 104, sx + 22, 148), fill=(*col, 255), outline=(226, 232, 240, 220), width=2)
            if done:
                d.line((sx - 8, 126, sx - 2, 132, sx + 10, 118), fill=(255, 255, 255, 255), width=3)
            _draw_rounded_rect(d, (sx - 36, 162, sx + 36, 174), 4, fill=(148, 163, 184, 220))
        # Approval comment & action card
        _draw_rounded_rect(d, (56, 206, w - 56, 344), 14, fill=(30, 37, 56, 255), outline=(66, 80, 118, 255), width=2)
        _draw_rounded_rect(d, (78, 226, 562, 276), 10, fill=(17, 21, 34, 255), outline=(71, 85, 105, 255), width=1)
        _draw_rounded_rect(d, (376, 294, 464, 326), 8, fill=(244, 63, 94, 60), outline=(244, 63, 94, 230), width=2)
        _draw_rounded_rect(d, (476, 294, 564, 326), 8, fill=(16, 185, 129, 255))

    elif kind == "data_table":
        # Batch action bar
        _draw_rounded_rect(d, (48, 54, w - 48, 102), 10, fill=(99, 102, 241, 45), outline=(99, 102, 241, 210), width=2)
        _draw_rounded_rect(d, (66, 70, 210, 86), 5, fill=(226, 232, 240, 255))
        _draw_rounded_rect(d, (414, 66, 488, 90), 6, fill=(30, 37, 56, 255), outline=(99, 102, 241, 200), width=1)
        _draw_rounded_rect(d, (498, 66, 576, 90), 6, fill=(99, 102, 241, 255))
        # Table header
        _draw_rounded_rect(d, (48, 116, w - 48, 152), 8, fill=(34, 42, 64, 255))
        # Rows with checkboxes + status badges
        badges = [(16, 185, 129), (245, 158, 11), (99, 102, 241), (244, 63, 94)]
        for i, bcol in enumerate(badges):
            ry = 162 + i * 46
            selected = i < 2
            _draw_rounded_rect(
                d, (48, ry, w - 48, ry + 38), 8,
                fill=(38, 44, 72, 255) if selected else (26, 32, 48, 255),
                outline=(99, 102, 241, 180) if selected else (48, 58, 84, 255),
                width=1,
            )
            _draw_rounded_rect(
                d, (64, ry + 11, 80, ry + 27), 4,
                fill=(99, 102, 241, 255) if selected else (17, 21, 34, 255),
                outline=(148, 163, 184, 255),
                width=1,
            )
            _draw_rounded_rect(d, (98, ry + 14, 224, ry + 24), 4, fill=(226, 232, 240, 220))
            _draw_rounded_rect(d, (254, ry + 14, 386, ry + 24), 4, fill=(148, 163, 184, 170))
            _draw_rounded_rect(d, (440, ry + 9, 514, ry + 29), 10, fill=(*bcol, 60), outline=(*bcol, 230), width=1)
            _draw_rounded_rect(d, (532, ry + 12, 574, ry + 26), 5, fill=(71, 85, 105, 180))

    else:  # empty_state
        # Centered illustrated card
        _draw_rounded_rect(d, (112, 62, w - 112, 338), 18, fill=(28, 35, 54, 255), outline=(66, 80, 118, 255), width=2)
        d.ellipse((276, 92, 364, 180), fill=(99, 102, 241, 45), outline=(34, 211, 238, 230), width=3)
        d.line((320, 116, 320, 156), fill=(255, 255, 255, 255), width=4)
        d.line((300, 136, 340, 136), fill=(255, 255, 255, 255), width=4)
        _draw_rounded_rect(d, (216, 202, 424, 218), 6, fill=(241, 245, 249, 255))
        _draw_rounded_rect(d, (176, 232, 464, 244), 5, fill=(148, 163, 184, 190))
        _draw_rounded_rect(d, (238, 272, 402, 310), 10, fill=(99, 102, 241, 255))
        _draw_rounded_rect(d, (280, 286, 360, 296), 4, fill=(255, 255, 255, 255))

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


PRESET_ELEMENTS = [
    {
        "kind": "filter_bar",
        "name": "数据筛选工具栏",
        "category": "查询筛选",
        "description": "顶部横向多条件组合筛选栏：包含实时关键词搜索框、状态与类型下拉选择器、主查询按钮，下方展示可单点关闭的已选筛选条件 Chip 标签与「清空筛选」入口，筛选变化即时过滤下方数据列表。",
    },
    {
        "kind": "kpi_cards",
        "name": "KPI 指标概览卡片组",
        "category": "数据展示",
        "description": "3~4 列响应式 KPI 指标卡组：每张卡片含主题图标、指标名称、等宽大号主数值（tabular-nums）、环比涨跌徽章（绿升/红降）及底部趋势折线微图；点击卡片可联动切换下方详情维度。",
    },
    {
        "kind": "drawer_detail",
        "name": "抽屉式详情编辑面板",
        "category": "表单浮层",
        "description": "右侧滑出式抽屉面板（宽 420~520px，带半透明遮罩）：点击列表行展开，支持基本信息查看与分组表单编辑、实时校验提示，底部吸底操作区提供「取消」「保存更改」及 Toast 成功反馈。",
    },
    {
        "kind": "approval_stepper",
        "name": "多步骤审批进度条",
        "category": "流程审批",
        "description": "企业级线性审批流程组件：清晰区分已完成（绿勾）、当前处理中（高亮脉冲）、待处理（灰态）节点，展示各节点审批人与耗时；下方附带审批意见输入框与「驳回 / 通过」双主操作按钮。",
    },
    {
        "kind": "data_table",
        "name": "高级表格与批量操作栏",
        "category": "表格列表",
        "description": "支持多选复选框的交互表格：勾选任意行后顶部平滑浮现高亮批量操作栏（显示已选数量，提供批量审批、批量导出、取消选择）；表格内含彩色状态胶囊、表头排序、行内快捷操作与分页器。",
    },
    {
        "kind": "empty_state",
        "name": "空状态与引导反馈卡",
        "category": "反馈引导",
        "description": "精致的居中空状态卡片：包含柔和主题几何图标、清晰主标题、一句话场景说明，以及主行动 CTA 按钮（如「立即新建」或「重置筛选条件」），避免搜索无结果或初始列表出现生硬空白。",
    },
]

CLINICAL_PRESET_ELEMENTS = [
    {
        "asset_file": "protocol_done.png",
        "name": "协议卡片（完成）",
        "category": "临床场景",
        "description": "MRI 扫描协议队列中的已完成状态卡片，包含已完成绿色标识、序列名称与采集完成信息。",
        "appearance_desc": "深色磨砂圆角协议卡片，顶部/右侧带有已完成状态标识、序列标题与关键扫描参数信息。",
        "effect_desc": "悬停边框微亮，点击呈现选中高亮态。",
        "interaction_desc": "点击选中该已完成序列并在主视窗查看重建图像，支持右键/菜单操作复扫或查看参数。",
    },
    {
        "asset_file": "protocol_done_qc_error.png",
        "name": "协议卡片（完成·质控异常）",
        "category": "临床场景",
        "description": "MRI 扫描协议队列中的已完成但存在图像质控异常的告警卡片，高亮提示运动伪影或质控未通过。",
        "appearance_desc": "深色圆角协议卡片，带有醒目橙红/黄色质控异常警示徽标与告警边框高亮。",
        "effect_desc": "告警边框与徽标常亮提示，悬停增强告警阴影反馈。",
        "interaction_desc": "点击展开质控异常原因说明，提供「一键复扫」或「忽略继续」等临床决策入口。",
    },
    {
        "asset_file": "protocol_pending.png",
        "name": "协议卡片（待扫描）",
        "category": "临床场景",
        "description": "MRI 扫描协议队列中的待执行状态卡片，展示尚未开始的序列名称与预计扫描时长。",
        "appearance_desc": "深灰低对比度圆角协议卡片，呈待执行静默态，展示序列名与预计耗时。",
        "effect_desc": "悬停卡片底色微亮并显示可拖拽/可点击反馈。",
        "interaction_desc": "点击可预设该序列扫描参数，支持拖动调整队列执行顺序或单独跳过。",
    },
    {
        "asset_file": "protocol_scanning.png",
        "name": "协议卡片（扫描中）",
        "category": "临床场景",
        "description": "MRI 扫描协议队列中的当前正在采集状态卡片，带高亮运行边框与实时扫描进度条。",
        "appearance_desc": "青蓝色高亮边框的激活态协议卡片，内部包含实时扫描进度条、剩余倒计时与序列参数。",
        "effect_desc": "边框带微弱呼吸发光或进度条动态推进效果，明确区分当前活跃采集任务。",
        "interaction_desc": "点击聚焦当前采集序列参数，联动顶部/底部扫描控制栏支持暂停或中止采集。",
    },
    {
        "asset_file": "mascot_normal.png",
        "name": "AI助手形象（正常）",
        "category": "临床场景",
        "description": "影像扫描工作台内置的 AI 智能助手常态 3D 器灵视觉形象，用于常态陪伴、流程引导与智能推荐提示。",
        "appearance_desc": "蓝色/青色光泽感的 3D 器灵悬浮形象，整体神态柔和、呈正常运行与待命状态。",
        "effect_desc": "轻微悬浮呼吸微动效，悬停时浮现快捷提问气泡。",
        "interaction_desc": "点击展开 AI 智能扫描助手对话或快捷建议浮层，协助技师优化协议与摆位。",
    },
    {
        "asset_file": "mascot_alert.png",
        "name": "AI助手形象（异常告警）",
        "category": "临床场景",
        "description": "影像扫描工作台 AI 智能助手的异常告警态 3D 器灵形象，当检测到患者移动、质控异常或安全风险时触发。",
        "appearance_desc": "橙红色/警示色调的 3D 器灵形象，伴随醒目告警光晕与紧急提示姿态。",
        "effect_desc": "告警光环脉冲闪烁，吸引技师立即注意异常状态。",
        "interaction_desc": "点击立即展开异常排查建议与一键处理动作（如提醒患者静止、触发复扫或呼叫对讲）。",
    },
    {
        "asset_file": "patient_portrait.png",
        "name": "患者画像",
        "category": "临床场景",
        "description": "扫描控制台的患者三维/立绘画像模块，直观呈现患者体位、扫描部位定位与线圈覆盖状态。",
        "appearance_desc": "深色科技感背景下的患者轮廓/立体画像视图，清晰标识头颅/躯干方向与当前检查部位。",
        "effect_desc": "目标检查部位可呈柔和发光高亮，支持鼠标悬停显示体位与线圈信息。",
        "interaction_desc": "点击切换/确认扫描部位与进床方向（头先进/足先进），联动右侧协议列表筛选。",
    },
    {
        "asset_file": "bore_monitor.png",
        "name": "检查舱监控画面",
        "category": "临床场景",
        "description": "MRI 检查舱内部实时监控视频视窗，用于技师在操作间实时观察患者在舱状态与安全情况。",
        "appearance_desc": "宽幅暗色监控视频卡片，呈现检查舱内实时画面及录制/状态角标。",
        "effect_desc": "悬停底部浮现半透明视频控制栏（放大、对讲、抓拍）。",
        "interaction_desc": "点击可放大全屏查看舱内细节，配合语音对讲按钮安抚患者或监测异常体动。",
    },
]


def _load_preset_png_bytes(spec: dict) -> bytes:
    asset_file = spec.get("asset_file")
    if asset_file:
        path = CLINICAL_PRESET_ASSETS_DIR / asset_file
        return path.read_bytes()
    return _render_schematic(spec["kind"])


async def seed_preset_elements(session: AsyncSession) -> None:
    res = await session.execute(
        select(SharedElement).where(SharedElement.is_preset == True)  # noqa: E712
    )
    active_specs = CLINICAL_PRESET_ELEMENTS
    active_names = {spec["name"] for spec in active_specs}
    by_name: dict[str, SharedElement] = {}
    dirty = False

    for el in res.scalars().all():
        if el.name not in active_names:
            # Retire legacy schematic presets cleanly so only the 8 clinical presets remain active
            if not el.is_deleted:
                el.is_deleted = True
                dirty = True
            continue
        by_name[el.name] = el

    for spec in active_specs:
        existing_el = by_name.get(spec["name"])
        if existing_el is not None:
            if existing_el.is_deleted:
                existing_el.is_deleted = False
                dirty = True
            needs_heal = False
            try:
                orig_path = get_nas_element_image_path(existing_el.image_hash)
                needs_heal = not orig_path.exists()
            except ValueError:
                needs_heal = True
            if needs_heal:
                png_bytes = _load_preset_png_bytes(spec)
                img_hash, nas_path, w, h, _ = save_immutable_element_image(png_bytes)
                existing_el.image_hash = img_hash
                existing_el.nas_image_path = str(nas_path)
                if not existing_el.base_width:
                    existing_el.base_width = w
                if not existing_el.base_height:
                    existing_el.base_height = h
                dirty = True
            else:
                # Ensure display & thumb variants exist for already-seeded presets
                get_nas_element_image_variant_path(existing_el.image_hash, "display")
                get_nas_element_image_variant_path(existing_el.image_hash, "thumb")

            # Backfill newly added structured fields if empty
            for field in ("appearance_desc", "effect_desc", "interaction_desc"):
                if spec.get(field) and not getattr(existing_el, field, None):
                    setattr(existing_el, field, spec[field])
                    dirty = True
            continue

        png_bytes = _load_preset_png_bytes(spec)
        img_hash, nas_path, w, h, _ = save_immutable_element_image(png_bytes)
        el = SharedElement(
            name=spec["name"],
            category=spec["category"],
            description=spec["description"],
            appearance_desc=spec.get("appearance_desc"),
            effect_desc=spec.get("effect_desc"),
            interaction_desc=spec.get("interaction_desc"),
            base_width=w,
            base_height=h,
            image_hash=img_hash,
            nas_image_path=str(nas_path),
            creator_ldap="system",
            version=1,
            is_deleted=False,
            is_preset=True,
        )
        session.add(el)
        dirty = True

    if dirty:
        await session.commit()
